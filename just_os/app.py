import glob
import hmac
import json
import logging
import os
import random
import secrets
import threading
import re
import sys
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Dict, Any, Generator, Optional, Tuple

from flask import Flask, Response, abort, redirect, render_template, request, jsonify, send_file
from werkzeug.middleware.proxy_fix import ProxyFix
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.exceptions import TooManyRequests

from config.settings import get_config
from just_os.clusters import SUGGESTED_QUESTIONS
from just_os.chat_manager import ChatManager
from just_os.database import redis_timeouts
from just_os import article_list, criteria
from just_os import eval_report
from just_os.scores import SCALE as SCORE_SCALE, row as scores_row
from just_os.decisions import ROUTERS, is_unigpt_model, origin
from just_os.extensions import flask_static_digest
from just_os import messages as msg
from just_os.references import normalize_doi

# INFO shows the "Timing:" lines of each answer in `docker compose logs web`
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
# Flask-Limiter reports a hit limit at INFO with the client IP in the line: keep addresses out of the logs
logging.getLogger("flask-limiter").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# a: A is better, b: B is better, tie: both are good, bad: both are bad
# Arena: each answer is rated on these criteria and scale (config/criteria.json, #54); the answer time is measured
ARENA_CRITERIA = criteria.ARENA
ARENA_LABELS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

APPEND_LOCK = threading.Lock()  # chat, feedback and arena logs (_append_jsonl)
# 404 in PROD_MODE (with /chat/feedback: nothing to rate, nowhere to save)
TEAM_PAGES = ("/eval", "/review", "/topics", "/arena", "/chat/feedback", "/recommend", "/articles", "/architecture",
              "/settings", "/test-chat")
# the GET pages the proxy password also opens in PROD_MODE (_test_chat_allowed); /topics/map is the topics page's iframe
PASSWORD_PAGES = ("/eval", "/settings", "/topics", "/topics/map")
# ?bg_color= on the home page (forrt.org embed): #RGB, #RRGGBB or #RRGGBBAA, else the default
HEX_COLOR = re.compile(r"#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})")
DEFAULT_BG_COLOR = "#fefdf6"
MAX_RECOMMENDATIONS = 20  # DOIs or links per /recommend form
# Largest request body (#84): a bigger one gets 413 before it is read into memory
MAX_REQUEST_BYTES = 1024 * 1024  # every route: a full /review save is the largest
MAX_CHAT_BYTES = 32 * 1024  # /chat: 2,000 characters are at most ~24 KB, even with every one \\u-escaped
# chat_id: the chat's Redis key (chat:<chat_id>). The page sends a UUID; the forrt.org widget's format is not in this
# repository, so any printable ASCII without spaces is accepted (a number too), only the length is capped. Other keys
# never start with chat: (feedback turns are feedback:turn:<turn_id>), so no chat_id can reach them.
CHAT_ID_PATTERN = re.compile(r"[\x21-\x7e]{1,128}")
FEEDBACK_TURN_PREFIX = "feedback:turn:"  # an answered turn kept one day for /chat/feedback (dev only)
# Logged at start whenever PROD_MODE is off: these pages and the chat log have no login
OPEN_TEAM_PAGES = tuple(page for page in TEAM_PAGES if page != "/chat/feedback")


def valid_chat_id(chat_id) -> Optional[str]:
    """The chat_id as a string, or None when it is missing, too long or not printable ASCII."""
    if isinstance(chat_id, int) and not isinstance(chat_id, bool):
        chat_id = str(chat_id)
    return chat_id if isinstance(chat_id, str) and CHAT_ID_PATTERN.fullmatch(chat_id) else None


def json_object() -> Optional[Dict[str, Any]]:
    """The request's JSON body when it is an object; None for broken JSON, arrays, strings, numbers..."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


NOT_AN_OBJECT = {"status": "error", "message": "Send a JSON object."}


def recommendation_rows(data: dict) -> Tuple[Optional[str], list]:
    """(problem, rows) for one /recommend form: each line a DOI or an http(s) link; rows for
    RECOMMENDATIONS_FILE, read by `./run curate --recommendations`."""
    lines = [line.strip() for line in str(data.get("items") or "").splitlines() if line.strip()]
    note, name = str(data.get("note") or "").strip(), str(data.get("name") or "").strip()
    if not lines:
        return "Paste at least one DOI or link.", []
    if len(lines) > MAX_RECOMMENDATIONS or len(note) > 1000 or len(name) > 100 or any(len(x) > 500 for x in lines):
        return f"At most {MAX_RECOMMENDATIONS} lines of 500 characters, a note of 1000 and a name of 100.", []
    rows = []
    for line in lines:
        doi = normalize_doi(line)
        link = line if re.match(r"https?://\S+$", line) else ""
        if not (doi or link):
            return f"Not a DOI or link: {line[:80]}", []
        rows.append({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "doi": doi or "",
                     "link_to_resource": link, "note": note, "name": name})
    return None, rows

# Review page (#8): per question one decision and scores on shared criteria and the same scale as the arena
# (config/criteria.json, #54), "n/a" when the bot gave no answer
REVIEW_DECISIONS = criteria.DECISIONS
REVIEW_CRITERIA = criteria.REVIEW
REVIEW_VALUES = ("", "n/a", *(str(v) for v in criteria.SCALE))
def review_rows(data: Dict[str, Any], items: Dict[str, Dict]) -> tuple:
    """(problem or None, score rows, #54) for a POST from /review:
    {"reviewer": name, "rubric": true when the rubric setting was on,
     "scores": {item key: {"decision", <criterion>: "1"-"5" or "n/a", "note", "rubric": {item id: "1"-"5"}}}}.
    One row per decision, criterion and rubric item scored, for the item's answer_id; the note goes with the
    first row of its answer."""
    reviewer = data.get("reviewer")
    scores = data.get("scores")
    if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > 80:
        return "Write your name (at most 80 characters) at the top.", []
    if not isinstance(scores, dict) or not scores or not set(scores) <= set(items):
        return "No scores, or scores for unknown questions.", []
    reviewer, setting = reviewer.strip(), "rubric" if data.get("rubric") is True else "default"
    rows, now = [], datetime.now(timezone.utc).isoformat(timespec="seconds")
    for item_key, s in scores.items():
        item = items[item_key]
        rubric = s.get("rubric", {}) if isinstance(s, dict) else None
        if not isinstance(s, dict) or s.get("decision", "") not in ("", *REVIEW_DECISIONS) or \
                any(str(s.get(k, "")) not in REVIEW_VALUES for k in REVIEW_CRITERIA) or \
                not isinstance(s.get("note", ""), str) or len(s.get("note", "")) > 2000 or \
                not isinstance(rubric, dict) or not set(rubric) <= {r["id"] for r in item.get("rubric", [])} or \
                any(str(v) not in REVIEW_VALUES[2:] for v in rubric.values()):
            return f"Invalid score for {item.get('id', item_key)}.", []
        answer = []

        def add(criterion, score, scale, row_setting="default"):
            answer.append(scores_row(item["answer_id"], item.get("id", ""), criterion, score, scale, "person", reviewer,
                                     now, setting=row_setting))

        if s.get("decision"):
            add("decision", s["decision"], None)
        for k in REVIEW_CRITERIA:
            if str(s.get(k, "")) not in ("", "n/a"):
                add(k, int(s[k]), SCORE_SCALE)
        for rubric_id, v in rubric.items():
            add(f"rubric:{rubric_id}", int(v), SCORE_SCALE, setting)
        if answer:
            answer[0]["note"] = s.get("note", "")
        elif s.get("note", "").strip():
            return f"The note on {item.get('id', item_key)} needs a decision or a score to be saved.", []
        rows += answer
    if not rows:
        return "Nothing scored yet.", []
    return None, rows


def valid_ratings(ratings) -> bool:
    """{"A": {"correct": s, "references": s, "clarity": s}, ...}, s on the shared scale, with at least one answer."""
    return (
        isinstance(ratings, dict)
        and bool(ratings)
        and all(
            isinstance(scores, dict)
            and set(scores) == set(ARENA_CRITERIA)
            and all(type(v) is int and v in criteria.SCALE for v in scores.values())
            for scores in ratings.values()
        )
    )


def leaderboard(ratings: list[dict]) -> list[dict]:
    """One row per model: number of ratings, mean per criterion, overall mean, mean time."""
    by_model: Dict[str, list] = {}
    for rating in ratings:
        by_model.setdefault(rating["model"], []).append(rating)
    rows = []
    for model, items in by_model.items():
        row = {"model": model, "ratings": len(items)}
        for criterion in ARENA_CRITERIA:
            row[criterion] = round(sum(i[criterion] for i in items) / len(items), 2)
        row["overall"] = round(sum(row[c] for c in ARENA_CRITERIA) / len(ARENA_CRITERIA), 2)
        row["seconds"] = round(sum(i["seconds"] for i in items) / len(items), 1)
        rows.append(row)
    return sorted(rows, key=lambda r: (-r["overall"], r["seconds"]))


class AnswerSlots:
    """Answers being written now: an answer holds a server thread for up to minutes, so RATE_LIMIT alone lets one
    client fill them all. Counted per process (each has its own threads)."""

    def __init__(self, per_ip: int, total: int):
        self.per_ip, self.total = per_ip, total  # 0: no limit
        self.running: Counter = Counter()
        self.lock = threading.Lock()

    def stream(self, chunks: Generator[str, None, None]) -> Response:
        """The streaming response holding one slot until it is closed, or 429/503 when none is free."""
        ip = get_remote_address()
        with self.lock:
            if self.per_ip and self.running[ip] >= self.per_ip:
                return _refused(429, "Please wait for your other questions to be answered, then try again.")
            if self.total and sum(self.running.values()) >= self.total:
                return _refused(503, "The bot is busy. Please try again in a minute.")
            self.running[ip] += 1
        response = Response(chunks, mimetype="text/event-stream")
        # also runs when the client leaves before or during the answer
        response.call_on_close(lambda: self._release(ip))
        return response

    def _release(self, ip: str) -> None:
        with self.lock:
            self.running[ip] -= 1
            if self.running[ip] <= 0:
                del self.running[ip]


def _refused(status: int, message: str) -> Response:
    response = jsonify({"status": "error", "message": message})
    response.status_code = status
    return response


class RateLimitManager:
    """
    Manages rate limiting configuration and functionality.
    """

    def __init__(self, app: Flask, config: Dict[str, Any]):
        """
        Initialize rate limiting for the application.

        Args:
            app: Flask application instance
            config: Configuration dictionary
        """
        self.app = app
        self.config = config

        # Initialize rate limiter
        self.limiter = Limiter(
            key_func=self._get_rate_limit_key,
            app=self.app,
            storage_uri=f"redis://{config['REDIS_HOST']}:{config['REDIS_PORT']}/{config['REDIS_DB']}",
            strategy="fixed-window",
            storage_options=redis_timeouts(),  # switch to the fallback promptly if Redis stops answering
            # A public worker keeps its own counters while Redis is unavailable.
            in_memory_fallback_enabled=bool(config.get("PROD_MODE")),
            swallow_errors=True,
        )

        # Register error handler for rate limit exceeded
        self.app.errorhandler(429)(self._handle_rate_limit_exceeded)

    def _get_rate_limit_key(self):
        return get_remote_address()

    def get_chat_rate_limit(self) -> str:
        """
        Get the rate limit for the chat endpoint from config.

        Returns:
            str: Rate limit string in the format "X per minute/hour"
        """
        # Check if rate limits are defined in config
        if "RATE_LIMIT" in self.config:
            return self.config["RATE_LIMIT"]
        
        return None

    def _handle_rate_limit_exceeded(self, e: TooManyRequests):
        """
        Handle rate limit exceeded errors with a proper JSON response.

        Args:
            e: The TooManyRequests exception

        Returns:
            Response: JSON response with error details
        """
        response = jsonify(
            {
                "status": "error",
                "message": "Rate limit exceeded. Please try again later.",
                "retry_after": e.description,
            }
        )
        response.status_code = 429
        return response

def warn_if_open(config: Dict[str, Any]) -> None:
    """PROD_MODE off (a team server): say at start that the team pages and the chat log are open to anyone who can
    reach this server, so it is never put on a public address by mistake."""
    if not config.get("PROD_MODE"):
        logger.warning("PROD_MODE is false: the team pages (%s) and chat logging have no authentication and are open "
                       "to anyone who can reach this server. Keep it on localhost or a private network; set "
                       "PROD_MODE=true for a public deployment.", ", ".join(OPEN_TEAM_PAGES))


class FlaskApp:
    """
    Main Flask application class that handles routes and services.
    """

    def __init__(self):
        """Initialize the Flask application with all necessary components."""
        # Load configuration
        self.config = get_config()
        if self.config.get("AUTO_DEFAULTS"):
            # the eval winners become the defaults of chat and arena (read again at every start)
            fallback = (self.config["CITATION_MODEL"], self.config.get("ROUTER") or "DECISION_ROUTER")
            chosen = eval_report.apply_auto_defaults(self.config, ROUTERS)
            logger.info("AUTO_DEFAULTS: %s (fallback: %s, %s)", chosen or "no eval results", *fallback)

        # Initialize Flask app
        self.app = Flask(__name__, static_folder="../public", static_url_path="")
        self.app.extensions["just_os"] = self  # config/gunicorn.py preloads the RAG service through this object
        self.app.secret_key = os.getenv("SECRET_KEY", secrets.token_hex(16))
        self.app.config.update(self.config)
        self.app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
        # static_url_for() in the templates: digested file names once `flask digest compile` has run
        flask_static_digest.init_app(self.app)
        if self.config["PROXY_FIX_X_FOR"]:
            # Behind a trusted reverse proxy: rate-limit by the client IP in X-Forwarded-For
            self.app.wsgi_app = ProxyFix(self.app.wsgi_app, x_for=self.config["PROXY_FIX_X_FOR"])

        # Initialize components
        self.chat_manager = ChatManager()
        self._rag_service = None
        self._rag_init_error: Optional[str] = None  # the last failed load (get_rag_service), for /ready

        # Initialize rate limiting
        self.rate_limit_manager = RateLimitManager(self.app, self.config)
        self.answer_slots = AnswerSlots(self.config["MAX_ANSWERS_PER_IP"], self.config["MAX_ANSWERS"])

        # Configure CORS for cross-origin API access
        self._configure_cors()

        # Set up routes
        self.setup_routes()

        warn_if_open(self.config)
        logger.debug("Flask application initialized")

    def _configure_cors(self):
        """
        Configure CORS (Cross-Origin Resource Sharing) to allow
        specified origins to access the API.
        """
        allowed_origins = self.config.get("ALLOWED_ORIGINS", [])
        
        if allowed_origins:
            CORS(
                self.app,
                resources={
                    r"/chat": {
                        "origins": allowed_origins,
                        "methods": ["POST", "OPTIONS"],
                        "allow_headers": ["Content-Type"],
                    }
                },
            )
            logger.info(f"CORS enabled for origins: {allowed_origins}")
        else:
            logger.debug("CORS not configured - no ALLOWED_ORIGINS specified")

    def _validate_message(self, message: str) -> tuple[bool, Optional[str]]:
        """
        Validate the user's message.

        Args:
            message: The message to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        max_length = self.config.get("MAX_MESSAGE_LENGTH", 2000)
        min_length = self.config.get("MIN_MESSAGE_LENGTH", 3)

        if len(message) < min_length:
            return False, f"Message too short (minimum {min_length} characters)"
        if len(message) > max_length:
            return False, f"Message too long (maximum {max_length} characters)"
        return True, None

    def setup_routes(self):
        """Set up all application routes."""

        @self.app.errorhandler(413)
        def request_too_large(error):
            return jsonify({"status": "error", "message": "The request is too large."}), 413

        @self.app.before_request
        def hide_team_pages():
            """PROD_MODE: the team pages do not exist for the public (the test chat: see _test_chat_allowed)."""
            if self.config.get("PROD_MODE") and request.path.startswith(TEAM_PAGES) and not self._test_chat_allowed():
                abort(404)

        @self.app.context_processor
        def page_links():
            """For templates/_nav.html: link to the arena only when it is on."""
            return {"prod_mode": bool(self.config.get("PROD_MODE")),
                    "nav_arena": self.config["ARENA_ENABLED"], "default_router": self.config.get("ROUTER") or "",
                    "nav_review": os.path.isfile(self.config.get("REVIEW_ITEMS_FILE") or ""),
                    "nav_topics": self._topic_map() is not None,
                    "nav_articles": os.path.isfile(self.config.get("CLUSTERS_FILE") or ""),
                    "nav_recommend": bool(self.config.get("RECOMMENDATIONS_FILE"))}

        def chat_page(chat_url=""):
            """The chat page; chat_url: where it sends questions when that is not /chat."""
            bg_color = request.args.get("bg_color", "")
            if not HEX_COLOR.fullmatch(bg_color):
                bg_color = DEFAULT_BG_COLOR

            return render_template(
                "index.html",
                bg_color=bg_color,
                models=self.chat_models(),
                default_model=self.config["CITATION_MODEL"],
                routers=ROUTERS,
                debug_panel=self._debug_panel() or self._test_chat_allowed(),
                suggestions=SUGGESTED_QUESTIONS,
                chat_url=chat_url,
            )

        @self.app.route("/")
        def home():
            if self.config.get("PROD_MODE"):
                return redirect("https://forrt.org/just-os-chatbot/")
            return chat_page()

        @self.app.route("/test-chat")
        def test_chat_page():
            """The chat page as a team page: a team instance behind the public host's password serves it,
            where / and /chat belong to the public bot (docs/deploy-contabo.md)."""
            return chat_page("/test-chat/chat")

        @self.app.route("/test-chat/chat", methods=["POST"])  # 404 in PROD_MODE (TEAM_PAGES)
        @self.app.route("/chat", methods=["POST"])
        @self.rate_limit_manager.limiter.limit(
            lambda: self.config.get("GLOBAL_CHAT_LIMIT") or "", key_func=lambda: "all-clients"
        )
        @self.rate_limit_manager.limiter.limit(
            self.rate_limit_manager.get_chat_rate_limit
        )
        def chat():
            """
            Chat endpoint that processes user messages and returns responses.
            Uses server-sent events for streaming responses.
            """
            request.max_content_length = MAX_CHAT_BYTES
            # Extract request data
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                data = {}
            user_message = data.get("message")
            chat_id = data.get("chat_id")
            # Optional: the built-in page can choose the answer model; the widget sends none
            model = data.get("model") or None
            # Optional: the built-in page asks for "partial" messages (#41); the widget does not
            stream = data.get("stream") is True
            # Optional topic check for this question (the page's dropdown; see ROUTERS)
            router = data.get("router") or None
            # Optional: the page's debug panel (?debug=1) asks for the trace of the turn
            debug = data.get("debug") is True and (self._debug_panel() or self._test_chat_allowed())
            if not isinstance(user_message, str):  # chat_id is checked by valid_chat_id below (a widget may send a number)
                logger.error("Invalid request data: 'message' must be a string")
                return jsonify(
                    {
                        "status": "error",
                        "message": "Invalid request data. 'message' and 'chat_id' are required.",
                    }
                ), 400
            if not isinstance(model, (str, type(None))) or not isinstance(router, (str, type(None))):
                return jsonify({"status": "error", "message": "Invalid request data."}), 400
            if self.config.get("PROD_MODE"):
                router = None  # like the model and the debug panel: the public page has no choice

            chat_id = valid_chat_id(chat_id)
            if chat_id is None:
                return jsonify({"status": "error", "message": "Invalid chat_id (at most 128 characters, no spaces)."}), 400
            if not isinstance(user_message, str):
                return jsonify({"status": "error", "message": "'message' must be text."}), 400

            # Validate message content
            is_valid, error_msg = self._validate_message(user_message)
            if not is_valid:
                logger.warning(f"Message validation failed: {error_msg}")
                return jsonify(
                    {
                        "status": "error",
                        "message": error_msg,
                    }
                ), 400

            if model is not None and model not in self.chat_models():
                return jsonify({"status": "error", "message": "Unknown model."}), 400
            if router is not None and router not in ROUTERS:
                return jsonify({"status": "error", "message": "Unknown topic check."}), 400

            return self.answer_slots.stream(
                self._generate_chat_response(user_message, chat_id, model, stream, router, debug))

        @self.app.route("/review")
        def review_page():
            """Human review of the bot's answers (#8): scores per question, saved as CSV."""
            items = self._review_items()
            if items is None:
                abort(404)
            return render_template("review.html", items=items, criteria=REVIEW_CRITERIA, decisions=REVIEW_DECISIONS,
                                   scale=criteria.SCALE_LABELS, levels=criteria.RUBRIC_LEVELS)

        @self.app.route("/topics")
        def topics_page():
            """The topic map of the index (PR #52, eval/topic_map/): the newest eval/results/topic_map_*.html,
            shown under the site's header and links."""
            path = self._topic_map()
            if path is None:
                abort(404)
            return render_template("topics.html", run=os.path.basename(path)[len("topic_map_"):-len(".html")])

        @self.app.route("/topics/map")
        def topics_map():
            path = self._topic_map()
            if path is None:
                abort(404)
            return send_file(os.path.abspath(path), mimetype="text/html")

        @self.app.route("/review/save", methods=["POST"])
        @self.rate_limit_manager.limiter.limit(self.rate_limit_manager.get_chat_rate_limit)
        def review_save():
            """One reviewer's scores -> SCORES_DIR/scores_review_<name>_<time>.jsonl, score rows (#54);
            a new file per save, never overwritten."""
            items = self._review_items()
            data = json_object()
            if data is None:
                return jsonify(NOT_AN_OBJECT), 400
            problem, rows = review_rows(data, {i["key"]: i for i in items or []})
            if problem:
                return jsonify({"status": "error", "message": problem}), 400
            name = re.sub(r"[^a-z0-9]+", "-", rows[0]["scorer"].lower()).strip("-")[:40] or "reviewer"
            folder = self.config.get("SCORES_DIR", "data/scores")
            # microseconds and a random suffix: two saves in the same second ("x" below) must not collide
            stamp = f"{datetime.now(timezone.utc):%y%m%d-%H%M%S-%f}-{secrets.token_hex(3)}"
            path = os.path.join(folder, f"scores_review_{name}_{stamp}.jsonl")
            try:
                os.makedirs(folder, exist_ok=True)
                with open(path, "x", encoding="utf-8") as f:
                    f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
            except OSError as error:  # the reviewer still has the Export CSV button
                logger.error("Could not save review %s: %s", path, error)
                return jsonify({"status": "error", "message": "Could not save on the server; use Export CSV."}), 500
            return jsonify({"status": "ok", "file": os.path.basename(path), "rows": len({r["answer_id"] for r in rows})})

        @self.app.route("/articles")
        def articles_page():
            """The FORRT article list: every resource FORRT wants in the bot and whether the index has it."""
            rows = article_list.load(self.config.get("CLUSTERS_FILE") or "")
            if not rows:
                abort(404)
            path = self.config["CLUSTERS_FILE"]
            return render_template("articles.html", rows=rows, summary=article_list.summary(rows),
                                   built=datetime.fromtimestamp(os.path.getmtime(path)).strftime("%d %b %Y %H:%M"))

        @self.app.route("/articles.csv")
        def articles_csv():
            """The whole article list as the CSV (all columns, with abstracts and where each row was found)."""
            path = self.config.get("CLUSTERS_FILE") or ""
            if not os.path.isfile(path):
                abort(404)
            return send_file(os.path.abspath(path), mimetype="text/csv", as_attachment=True,
                             download_name="forrt_article_list.csv")

        @self.app.route("/architecture")
        def architecture_page():
            """How the bot answers and how the index is built, with this server's settings, prompts and a search."""
            from just_os import architecture  # imports the pipeline (torch): only for this page

            return render_template("architecture.html", **architecture.page(self.config, self.get_rag_service()))

        @self.app.route("/settings")
        def settings_page_view():
            """Every chosen setting and vector space, read-only (dev only: TEAM_PAGES)."""
            from just_os import settings_page  # imports the pipeline (torch) via architecture: only for this page

            return render_template("settings.html", **settings_page.page(self.config, self.get_rag_service()))

        @self.app.route("/recommend")
        def recommend_page():
            """Recommend studies for the library (a form for people who do not use the command line)."""
            if not self.config.get("RECOMMENDATIONS_FILE"):
                abort(404)
            return render_template("recommend.html", max_items=MAX_RECOMMENDATIONS)

        @self.app.route("/recommend/save", methods=["POST"])
        @self.rate_limit_manager.limiter.limit(self.rate_limit_manager.get_chat_rate_limit)
        def recommend_save():
            path = self.config.get("RECOMMENDATIONS_FILE")
            if not path:
                abort(404)
            data = json_object()
            if data is None:
                return jsonify(NOT_AN_OBJECT), 400
            problem, rows = recommendation_rows(data)
            if problem:
                return jsonify({"status": "error", "message": problem}), 400
            try:
                os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
                with APPEND_LOCK, open(path, "a", encoding="utf-8") as f:
                    f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
            except OSError as error:  # unlike a chat log line, a recommendation must not vanish silently
                logger.error("Could not save recommendations to %s: %s", path, error)
                return jsonify({"status": "error", "message": "Could not save on the server. Please tell the team."}), 500
            return jsonify({"status": "ok", "message": f"Thank you: {len(rows)} recommendation(s) saved for the team to check."})

        @self.app.route("/chat/feedback", methods=["POST"])
        @self.rate_limit_manager.limiter.limit(
            self.rate_limit_manager.get_chat_rate_limit
        )
        def chat_feedback():
            """Store Good/Bad and an optional comment for one answer (once per turn)."""
            data = json_object()
            if data is None:
                return jsonify(NOT_AN_OBJECT), 400
            rating, comment = data.get("rating"), data.get("comment") or ""
            if rating not in ("good", "bad") or not isinstance(comment, str) or len(comment) > 2000:
                return jsonify({"status": "error", "message": "Send rating good or bad and a comment of at most 2000 characters."}), 400
            turn_id = data.get("turn_id")
            # getdel: one feedback per answer
            turn = self.chat_manager.redis.getdel(f"{FEEDBACK_TURN_PREFIX}{turn_id}") if isinstance(turn_id, str) else None
            if turn is None:
                return jsonify({"status": "error", "message": "Unknown or already rated answer."}), 404
            turn = json.loads(turn)
            row = {
                "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "rating": rating,
                "comment": comment.strip(),
                **{k: turn[k] for k in ("turn_id", "chat_id", "model", "question", "outcome", "answer", "references")},
                "answer_time": turn["time"],
            }
            self._append_jsonl(self.config.get("CHAT_FEEDBACK_FILE"), [json.dumps(row)])
            return jsonify({"status": "ok"})

        @self.app.route("/eval")
        def eval_page():
            """What the bot uses and why (one row per setting), then every result behind it, folded."""
            folder = self.config.get("EVAL_RESULTS_DIR", "eval/results")
            arena = []
            if self.config["ARENA_ENABLED"]:
                try:
                    arena = leaderboard(self._arena_ratings())
                except Exception as error:  # no Redis: the tables from files still show
                    logger.warning("Arena ratings unavailable for /eval: %s", error)
            runs = eval_report.answer_runs(folder)
            classifiers = eval_report.classifier_runs(folder)
            for run in runs:
                run["score"] = eval_report.score(run)

            def group(kind: str, search: bool, score: str) -> list:
                """The newest run per model (or configuration) of one kind of run."""
                return eval_report.by_model([r for r in runs if r["kind"] == kind and
                                             r["config"].startswith("search-") == search], score)

            answer_today, answer_other = eval_report.answer_model_rows(runs)
            pair_choice = eval_report.best_pair(eval_report.pair_results(folder), answer_today)
            defaults = eval_report.best_defaults(folder, ROUTERS)
            classifier_models = eval_report.by_model(classifiers, "accuracy")
            embeddings = eval_report.embedding_runs(folder)
            chunking = eval_report.chunking_runs(folder)
            people = eval_report.people_and_judges(self.config.get("SCORES_DIR", "data/scores"),
                                                   self.config.get("ANSWERS_DIR", "data/answers"))
            if self.config.get("PROD_MODE"):  # behind the password, but names stay with the team
                names = sorted({n for r in people.get("reviewers", []) for n in (r["a"], r["b"])})
                alias = {n: f"reviewer {i}" for i, n in enumerate(names, 1)}
                for r in people.get("reviewers", []):
                    r["a"], r["b"] = alias[r["a"]], alias[r["b"]]
            return render_template(
                "eval.html",
                answer_today=answer_today,
                answer_other=answer_other,
                decisions=eval_report.decisions(self.config, defaults, ROUTERS, answer_today, pair_choice,
                                                classifier_models, embeddings, chunking),
                pair_choice=pair_choice,
                pair_margins={"correct": eval_report.PAIR_CORRECT_MARGIN, "score": eval_report.PAIR_SCORE_MARGIN,
                              "p95": eval_report.PAIR_P95_TARGET},
                pairs=eval_report.pair_results(folder),
                people=people,
                answer_models=group("full pipeline", False, "correct"),
                papers_models=sorted(group("papers", False, "judge"), key=lambda r: -(r["score"] or -1)),
                defaults=defaults,
                questions=eval_report.question_spread(os.path.dirname(os.path.abspath(folder))),
                routers=ROUTERS,
                forrt_models={r["model"]: r for r in group("FORRT pages", False, "hit")},
                search_configs=group("papers", True, "hit"),
                classifier_models=classifier_models,
                runs=runs,
                classifiers=classifiers,
                embeddings=embeddings,
                chunking=chunking,
                arena=arena,
                criteria=ARENA_CRITERIA,
                scale=criteria.SCALE_LABELS,
                uni_price=eval_report.uni_price,
            )

        @self.app.route("/up")
        def up():
            """Liveness (Docker healthcheck, Kubernetes livenessProbe): the process answers."""
            return "ok"

        @self.app.route("/ready")
        def ready():
            """Readiness (Kubernetes startupProbe and readinessProbe): 200 once the models and index are loaded, 503
            before. Redis is reported but does not decide: without it /chat still answers (no chat memory, local
            production counters), so a Redis outage must not take every pod out of the Service. Only reads state: never starts a
            load or waits for one; the Redis ping fails after REDIS_TIMEOUT (2 s, no retries), within the probe's 5 s."""
            rag = self._rag_state()
            try:
                redis = "ok" if self.chat_manager.redis.ping() else "error"
            except Exception as error:
                logger.warning("Readiness: Redis ping failed: %s", error)
                redis = "error"
            if rag != "ok":
                return jsonify({"status": "not ready", "rag": rag, "redis": redis}), 503
            return jsonify({"status": "ready" if redis == "ok" else "degraded", "rag": rag, "redis": redis}), 200

        @self.app.route("/arena")
        def arena():
            """Arena page: chosen models answer the same question; the user rates each answer."""
            if not self.config["ARENA_ENABLED"]:
                abort(404)
            return render_template(
                "arena.html",
                # the default answer model first, marked like on the chat page
                models=sorted(self.arena_models(), key=lambda m: m != self.config["CITATION_MODEL"]),
                default_model=self.config["CITATION_MODEL"],
                max_models=self.config["ARENA_MAX_MODELS"],
                routers=ROUTERS,
                criteria=ARENA_CRITERIA,
                scale=criteria.SCALE_LABELS,
                blind=self.config["ARENA_BLIND"],
            )

        @self.app.route("/arena/chat", methods=["POST"])
        @self.rate_limit_manager.limiter.limit(
            self.rate_limit_manager.get_chat_rate_limit
        )
        def arena_chat():
            """Answer one question with each chosen model (names hidden until rated)."""
            if not self.config["ARENA_ENABLED"]:
                abort(404)
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                data = {}
            user_message = data.get("message")
            if not isinstance(user_message, str):
                return jsonify({"status": "error", "message": "'message' is required."}), 400
            is_valid, error_msg = self._validate_message(user_message)
            if not is_valid:
                return jsonify({"status": "error", "message": error_msg}), 400
            available = self.arena_models()
            models = data.get("models") or available
            if (
                not isinstance(models, list)
                or not all(isinstance(m, str) for m in models)
                or not models
                or len(set(models)) != len(models)
                or any(m not in available for m in models)
                or len(models) > self.config["ARENA_MAX_MODELS"]
            ):
                limit = self.config["ARENA_MAX_MODELS"]
                return jsonify({"status": "error", "message": f"Choose 1 to {limit} models from the list."}), 400
            # Random order: the card position must not give away the model
            router = data.get("router") or None
            if router is not None and (not isinstance(router, str) or router not in ROUTERS):
                return jsonify({"status": "error", "message": "Unknown topic check."}), 400
            models = random.sample(models, len(models))
            return self.answer_slots.stream(self._generate_arena_response(user_message, models, router))

        @self.app.route("/arena/rate", methods=["POST"])
        @self.rate_limit_manager.limiter.limit(self.rate_limit_manager.get_chat_rate_limit)
        def arena_rate():
            """Store ratings per answer and criterion, then reveal the model names."""
            if not self.config["ARENA_ENABLED"]:
                abort(404)
            data = json_object()
            if data is None:
                return jsonify(NOT_AN_OBJECT), 400
            ratings = data.get("ratings")
            if not valid_ratings(ratings):
                names = ", ".join(ARENA_CRITERIA)
                return jsonify({"status": "error", "message": f"Rate each answer {criteria.SCALE[0]}-{criteria.SCALE[-1]} on: {names}."}), 400
            key = f"arena:battle:{data.get('battle_id')}"
            # check the labels before the battle is used up: a bad request must leave it to rate again
            battle = self.chat_manager.redis.get(key)
            if battle is None:
                return jsonify({"status": "error", "message": "Unknown or already rated battle."}), 404
            if any(label not in json.loads(battle)["answers"] for label in ratings):
                return jsonify({"status": "error", "message": "Unknown answer label."}), 400
            # getdel: one rating round per battle (a second request that got here at the same time finds nothing)
            battle = self.chat_manager.redis.getdel(key)
            if battle is None:
                return jsonify({"status": "error", "message": "Unknown or already rated battle."}), 404
            battle = json.loads(battle)
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            rows = [
                json.dumps({
                    "time": now,
                    "battle_id": data.get("battle_id"),
                    "question": battle["question"],
                    "model": battle["answers"][label]["model"],
                    "seconds": battle["answers"][label]["seconds"],
                    "timings": battle.get("timings", {}),
                    **scores,
                    "answer": battle["answers"][label].get("answer", ""),
                    "sources": battle["answers"][label].get("sources", ""),
                })
                for label, scores in ratings.items()
            ]
            self.chat_manager.redis.rpush("arena:ratings", *rows)
            self._save_ratings_to_file(rows)
            return jsonify({
                "status": "ok",
                "models": {label: a["model"] for label, a in battle["answers"].items()},
            })

        @self.app.route("/arena/leaderboard")
        def arena_leaderboard():
            """Mean rating per model and criterion, mean answer time, number of ratings."""
            if not self.config["ARENA_ENABLED"]:
                abort(404)
            return jsonify(leaderboard(self._arena_ratings()))

        @self.app.route("/arena/ratings")
        def arena_ratings():
            """All stored ratings (for analysis)."""
            if not self.config["ARENA_ENABLED"]:
                abort(404)
            return jsonify(self._arena_ratings())

    def _save_ratings_to_file(self, rows: list[str]) -> None:
        """Append ratings to ARENA_RATINGS_FILE; Redis stays the source of the leaderboard."""
        self._append_jsonl(self.config.get("ARENA_RATINGS_FILE"), rows)

    def _topic_map(self) -> Optional[str]:
        """The newest topic map page (eval/topic_map/page.py), or None."""
        maps = sorted(glob.glob(os.path.join(self.config.get("EVAL_RESULTS_DIR", "eval/results"), "topic_map_*.html")))
        return maps[-1] if maps else None

    def _review_items(self) -> Optional[list]:
        """The review questions (eval/build_review.py), or None when the file is missing."""
        try:
            with open(self.config.get("REVIEW_ITEMS_FILE") or "", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _append_jsonl(self, path: Optional[str], rows: list[str]) -> None:
        """Append JSON lines to path (empty path: do nothing).

        One lock for all threads: a chat log line holds the whole answer (often > 8 KB), which Python
        writes in several system calls, so two answers finishing at once could interleave their lines."""
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with APPEND_LOCK, open(path, "a", encoding="utf-8") as file:
                file.write("".join(row + "\n" for row in rows))
        except OSError as error:  # a log write must never fail the user's request
            logger.warning("Could not append to %s: %s", path, error)

    def _log_turn(
        self, question: str, chat_id: str, model: Optional[str], response: Dict[str, Any],
        router: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Append a final chat message to CHAT_LOG_FILE and keep it one day in Redis, so
        feedback can refer to it by turn_id. Returns the message with its turn_id.
        PROD_MODE: nothing is kept and there is no turn_id, so the page shows no feedback buttons."""
        if self.config.get("PROD_MODE"):
            return response
        turn_id = str(uuid.uuid4())
        default = "answered" if response.get("status") == "complete" else "error"
        lang = msg.confident_language(question)
        answer_lang = msg.confident_language(re.sub(r"<[^>]+>", " ", response.get("message", "")))
        row = json.dumps({
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "turn_id": turn_id,
            "chat_id": chat_id,
            "model": model or self.config["CITATION_MODEL"],
            "router": router or self.config.get("ROUTER") or "default",
            "question": question,
            # language of the question and of the answer (None: too short to tell), to find answers
            # in another language than the question
            "lang": lang,
            "answer_lang": answer_lang,
            "outcome": response.get("outcome", default),  # cached answers have none
            "answer": response.get("message", ""),  # HTML, as shown
            "references": (response.get("metadata") or {}).get("references", []),
            # seconds per step: classify_s, search_s, rerank_s, answer_s, total_s
            "timings": response.get("timings", {}),
        })
        self._append_jsonl(self.config.get("CHAT_LOG_FILE"), [row])
        if lang and answer_lang and lang != answer_lang:
            logger.warning("Answer language %s differs from the question's (%s), turn %s", answer_lang, lang, turn_id)
        try:
            self.chat_manager.redis.set(f"{FEEDBACK_TURN_PREFIX}{turn_id}", row, ex=86400)
        except Exception as error:  # no Redis: the answer still goes out, without feedback
            logger.warning("Could not keep chat turn for feedback: %s", error)
            return response
        return {**response, "turn_id": turn_id}

    def _arena_ratings(self) -> list[dict]:
        return [json.loads(r) for r in self.chat_manager.redis.lrange("arena:ratings", 0, -1)]

    def chat_models(self) -> list[str]:
        """Models the chat page offers: CITATION_MODEL first, then the arena models (PROD_MODE: only it)."""
        if self.config.get("PROD_MODE"):
            return [self.config["CITATION_MODEL"]]
        return list(dict.fromkeys([self.config["CITATION_MODEL"], *self.arena_models()]))

    def _test_chat_allowed(self) -> bool:
        """A request for the test chat or a PASSWORD_PAGES page (GET) that passed the reverse proxy's password
        (TEST_CHAT_SECRET; empty: never)."""
        secret = self.config.get("TEST_CHAT_SECRET")
        return (bool(secret)
                and (request.path in ("/test-chat", "/test-chat/chat")
                     or (request.method == "GET" and request.path in PASSWORD_PAGES))
                and hmac.compare_digest(request.headers.get("X-Test-Chat", "").encode(), secret.encode()))

    def _debug_panel(self) -> bool:
        return bool(self.config.get("DEBUG_PANEL", True)) and not self.config.get("PROD_MODE")

    def arena_models(self) -> list[str]:
        """ARENA_MODELS, without OpenScholar when its server is not configured."""
        models = [m.strip() for m in self.config["ARENA_MODELS"].split(",") if m.strip()]
        if not self.config.get("OPENSCHOLAR_BASE_URL"):
            models = [m for m in models if m != self.config.get("OPENSCHOLAR_MODEL")]
        # uniGPT's own model ids need its key, unless BASE_URL is uniGPT itself
        unigpt = origin(self.config.get("UNIGPT_BASE_URL"))
        on_unigpt = unigpt is not None and origin(self.config.get("BASE_URL")) == unigpt
        if not self.config.get("UNIGPT_API_KEY") and not on_unigpt:
            models = [m for m in models if not is_unigpt_model(m)]
        return models

    def _generate_arena_response(
        self, user_message: str, models: list[str], router: Optional[str] = None
    ) -> Generator[str, None, None]:
        """
        Stream an arena round. Answers get labels A, B, C, ...; with ARENA_BLIND the model
        names stay hidden until the user rates. The round is kept in Redis for one day.
        """
        rag_service = self.get_rag_service()
        if not rag_service:
            yield json.dumps({"status": "error", "message": "RAG service is not available in this environment."}) + "\n"
            return
        options = {"router": router} if router else {}  # without it the call is as before
        for chunk in rag_service.get_arena_response(user_message, models, **options):
            if "responses" in chunk:
                battle_id = str(uuid.uuid4())
                answers = {}
                for label, response in zip(ARENA_LABELS, chunk["responses"]):
                    answers[label] = {
                        "model": response["model"],
                        "seconds": response["seconds"],
                        "answer": response.get("message", ""),  # HTML, as shown on the card
                        "sources": response.get("sources", ""),
                        "error": bool(response.get("error")),  # the model gave no answer (eval/answers.py)
                    }
                    response["label"] = label
                    if self.config["ARENA_BLIND"]:
                        del response["model"]  # names appear after the ratings
                self.chat_manager.redis.set(
                    f"arena:battle:{battle_id}",
                    json.dumps({"question": user_message, "answers": answers, "timings": chunk.get("timings", {})}),
                    ex=86400,
                )
                # Every round, rated or not (ratings.jsonl rows carry the same battle_id)
                self._append_jsonl(self.config.get("ARENA_ROUNDS_FILE"), [json.dumps({
                    "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "battle_id": battle_id,
                    "question": user_message,
                    "answers": answers,
                    "timings": chunk.get("timings", {}),  # classify_s, search_s, rerank_s (shared)
                })])
                chunk["battle_id"] = battle_id
            yield json.dumps(chunk) + "\n"

    def _generate_chat_response(
        self, user_message: str, chat_id: str, model: Optional[str] = None, stream: bool = False,
        router: Optional[str] = None, debug: bool = False,
    ) -> Generator[str, None, None]:
        """
        Generate chat responses as a stream.

        Args:
            user_message: The user's message
            chat_id: The chat session ID

        Yields:
            JSON-encoded response chunks
        """
        try:
            # Lazy-load RAG service only when needed
            rag_service = self.get_rag_service()
            if rag_service:
                # without the flag the call is exactly as before #41 (widget, older services)
                options = {**({"stream": True} if stream else {}), **({"router": router} if router else {}),
                           **({"debug": True} if debug else {})}
                for response in rag_service.get_response(user_message, chat_id, model, **options):
                    if response.get("status") in ("complete", "error"):
                        response = self._log_turn(user_message, chat_id, model, response, router)
                    yield json.dumps(response) + "\n"
            else:
                yield (
                    json.dumps(
                        {
                            "status": "error",
                            "message": "RAG service is not available in this environment.",
                        }
                    )
                    + "\n"
                )

        except Exception as e:
            logger.error("Error processing chat request: %s", type(e).__name__ if self.config.get("PROD_MODE") else e)
            error = {"status": "error", "message": msg.message("unexpected_error", user_message), "outcome": "error"}
            yield json.dumps(self._log_turn(user_message, chat_id, model, error, router)) + "\n"

    def get_rag_service(self):
        """
        Lazy-load the RAG service only when needed.

        Returns:
            The RAG service instance or None if initialization fails
        """
        if self._rag_service is None:
            try:
                from just_os.rag_service import create_rag_service

                # one load per process (rag_service's lock); a recent failure is not retried at once
                self._rag_service = create_rag_service(self.config, self.chat_manager)
                self._rag_init_error = None
                logger.debug("RAG service initialized")
            except Exception as e:
                self._rag_init_error = f"{e.__class__.__name__}: {e}"
                logger.error(f"Failed to initialize RAG service: {str(e)}")
                return None

        return self._rag_service

    def _rag_state(self) -> str:
        """ok, failed or loading, without loading anything (rag_service is only imported once a load began)."""
        if self._rag_service is not None:
            return "ok"
        module = sys.modules.get("just_os.rag_service")
        loaded, error = module.rag_status() if module is not None else (False, None)
        if loaded:
            return "ok"
        return "failed" if (error or self._rag_init_error) else "loading"

    def create_app(self) -> Flask:
        """
        Finalize and return the Flask application instance.

        Returns:
            Flask: The configured Flask application
        """
        return self.app


def get_app():
    # Create application instance
    flask_app = FlaskApp()
    return flask_app.create_app()
