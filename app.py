import os
import json
import uuid
import random
import string
import sqlite3
import urllib.request
from threading import Lock

from flask import Flask, request, send_from_directory
from flask_socketio import SocketIO, emit, join_room

app = Flask(__name__, static_folder="static")
app.config["SECRET_KEY"] = os.environ.get(
    "SECRET_KEY", "change-this-before-deploying"
)

socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
MINI_APP_URL = os.environ.get(
    "MINI_APP_URL", "https://gamers-arena-7.onrender.com"
)
DATABASE = os.environ.get("DATABASE_PATH", "gamers_arena.db")

# Online users and active games are kept in memory for this single-process service.
users = {}          # Special User ID -> Socket.IO session ID
sid_to_user = {}    # Socket.IO session ID -> Special User ID
invitations = {}
games = {}
webhook_lock = Lock()
webhook_configured = False

WIN_LINES = [
    [0, 1, 2], [3, 4, 5], [6, 7, 8],
    [0, 3, 6], [1, 4, 7], [2, 5, 8],
    [0, 4, 8], [2, 4, 6]
]

RIDDLES = [
    ("What has keys but cannot open locks?", "piano"),
    ("What gets wetter as it dries?", "towel"),
    ("What has a face and two hands but no arms?", "clock"),
    ("What has one eye but cannot see?", "needle"),
    ("What goes up but never comes down?", "age"),
    ("What has a neck but no head?", "bottle"),
    ("What has many teeth but cannot bite?", "comb"),
    ("What travels around the world while staying in one corner?", "stamp"),
    ("What has words but never speaks?", "book"),
    ("What has legs but cannot walk?", "table"),
    ("What belongs to you but other people use it more?", "name"),
    ("What has a ring but no finger?", "telephone"),
    ("What comes down but never goes up?", "rain"),
    ("What has a head and a tail but no body?", "coin"),
    ("What can you catch but not throw?", "cold"),
    ("What is full of holes but holds water?", "sponge"),
    ("What has cities but no houses?", "map"),
    ("What runs but never walks?", "river"),
    ("What fills a room but takes no space?", "light"),
    ("What begins with T, ends with T and has T in it?", "teapot"),
    ("What has branches but no fruit?", "bank"),
    ("What is always in front of you but cannot be seen?", "future"),
    ("What has a thumb and four fingers but is not alive?", "glove"),
    ("What has an end but no beginning?", "stick"),
    ("What has a bed but never sleeps?", "river"),
    ("What has one horn and gives milk?", "cow"),
    ("What can you break without touching it?", "promise"),
    ("What has four wheels and flies?", "garbage truck"),
    ("What goes through towns and over hills but never moves?", "road"),
    ("What has a bottom at the top?", "leg")
]


def db():
    connection = sqlite3.connect(DATABASE, timeout=20)
    connection.row_factory = sqlite3.Row
    return connection


def init_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS players (
                user_id TEXT PRIMARY KEY,
                points INTEGER DEFAULT 0,
                played INTEGER DEFAULT 0,
                won INTEGER DEFAULT 0,
                lost INTEGER DEFAULT 0
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS reward_claims (
                user_id TEXT NOT NULL,
                round_id TEXT NOT NULL,
                PRIMARY KEY(user_id, round_id)
            )
        """)


init_db()


def player_stats(user_id):
    with db() as con:
        row = con.execute(
            "SELECT points, played, won, lost FROM players WHERE user_id=?",
            (user_id,)
        ).fetchone()

    return dict(row) if row else {
        "points": 0, "played": 0, "won": 0, "lost": 0
    }


def send_stats(user_id):
    sid = users.get(user_id)
    if sid:
        socketio.emit("stats_update", player_stats(user_id), to=sid)


def create_user_id():
    while True:
        user_id = "GA" + "".join(random.choices(string.digits, k=6))
        with db() as con:
            exists = con.execute(
                "SELECT 1 FROM players WHERE user_id=?", (user_id,)
            ).fetchone()
        if not exists:
            return user_id


def telegram_api(method, payload):
    if not BOT_TOKEN:
        return None

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    request_data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=request_data,
        headers={"Content-Type": "application/json"}
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as error:
        print("Telegram API error:", error)
        return None


def configure_webhook():
    global webhook_configured

    if not BOT_TOKEN or webhook_configured:
        return

    with webhook_lock:
        if webhook_configured:
            return

        result = telegram_api("setWebhook", {
            "url": MINI_APP_URL.rstrip("/") + "/telegram-webhook"
        })

        if result and result.get("ok"):
            webhook_configured = True
            print("Telegram webhook configured.")
        else:
            print("Telegram webhook setup failed.")


@app.before_request
def setup_webhook():
    configure_webhook()


@app.route("/")
def home():
    return send_from_directory("static", "index.html")


@app.route("/health")
def health():
    return {"status": "ok"}


@app.route("/bot-status")
def bot_status():
    return {
        "bot_configured": bool(BOT_TOKEN),
        "mini_app_url": MINI_APP_URL
    }


@app.route("/telegram-webhook", methods=["POST"])
def telegram_webhook():
    update = request.get_json(silent=True) or {}
    message = update.get("message") or update.get("edited_message")

    if not message:
        return {"ok": True}

    text = (message.get("text") or "").strip()
    chat_id = message.get("chat", {}).get("id")

    if chat_id and text.startswith("/start"):
        telegram_api("sendMessage", {
            "chat_id": chat_id,
            "text": (
                "Welcome to Gamers Arena! 🎮\n\n"
                "Get ready to challenge your friends, play exciting games, "
                "earn points and climb the scoreboard!\n\n"
                "Tap below to enter the arena and start playing."
            ),
            "reply_markup": {
                "inline_keyboard": [[{
                    "text": "🎮 Open Mini App",
                    "web_app": {"url": MINI_APP_URL}
                }]]
            }
        })

    return {"ok": True}


def current_user():
    return sid_to_user.get(request.sid)


def get_winner(board):
    for line in WIN_LINES:
        a, b, c = line
        if board[a] and board[a] == board[b] == board[c]:
            return board[a], line
    return None, None


def award_game(user_id, result, round_id, points=10):
    if result not in ("win", "loss", "draw"):
        return False

    with db() as con:
        try:
            con.execute(
                "INSERT INTO reward_claims(user_id, round_id) VALUES(?,?)",
                (user_id, round_id)
            )
        except sqlite3.IntegrityError:
            return False

        if result == "win":
            con.execute("""
                UPDATE players
                SET points=points+?, played=played+1, won=won+1
                WHERE user_id=?
            """, (points, user_id))
        elif result == "loss":
            con.execute("""
                UPDATE players SET played=played+1, lost=lost+1
                WHERE user_id=?
            """, (user_id,))
        else:
            con.execute(
                "UPDATE players SET played=played+1 WHERE user_id=?",
                (user_id,)
            )

    send_stats(user_id)
    return True


@socketio.on("connect")
def socket_connected():
    print("Player connected:", request.sid)


@socketio.on("register")
def register(data):
    requested = str((data or {}).get("user_id", "")).upper().strip()

    # Reuse a saved Special User ID if it exists; otherwise create one.
    with db() as con:
        row = con.execute(
            "SELECT user_id FROM players WHERE user_id=?",
            (requested,)
        ).fetchone()

        if row:
            user_id = requested
        else:
            user_id = create_user_id()
            con.execute(
                "INSERT INTO players(user_id) VALUES(?)",
                (user_id,)
            )

    old_id = sid_to_user.get(request.sid)
    if old_id and users.get(old_id) == request.sid:
        users.pop(old_id, None)

    # If this account was already connected elsewhere, the newest session
    # becomes its active session.
    previous_sid = users.get(user_id)
    if previous_sid and previous_sid != request.sid:
        sid_to_user.pop(previous_sid, None)

    users[user_id] = request.sid
    sid_to_user[request.sid] = user_id

    emit("registered", {"user_id": user_id})
    emit("stats_update", player_stats(user_id))


@socketio.on("connect_friend")
def connect_friend(data):
    my_id = current_user()
    friend_id = str((data or {}).get("friend_id", "")).upper().strip()

    if not my_id:
        emit("friend_not_found", {
            "message": "Your player session is not ready. Please refresh the app."
        })
        return

    if not friend_id or friend_id == my_id:
        emit("friend_not_found", {
            "message": "Enter another player's valid Special User ID."
        })
        return

    # First confirm that the Special User ID actually exists in the database.
    with db() as con:
        row = con.execute(
            "SELECT user_id FROM players WHERE user_id=?",
            (friend_id,)
        ).fetchone()

    if not row:
        emit("friend_not_found", {
            "message": "That Special User ID does not exist. Check the ID and try again."
        })
        return

    # A player must be online to receive an immediate game invitation.
    friend_sid = users.get(friend_id)
    if not friend_sid:
        emit("friend_not_found", {
            "message": "Player exists, but is offline. Ask them to open Gamers Arena."
        })
        return

    emit("friend_found", {"friend_id": friend_id})


@socketio.on("send_invite")
def send_invite(data):
    my_id = current_user()
    data = data or {}
    friend_id = str(data.get("friend_id", "")).upper().strip()
    game_name = str(data.get("game", "Tic-Tac-Toe"))

    if game_name not in ("Tic-Tac-Toe", "Riddles"):
        emit("error_message", {"message": "Invalid game invitation."})
        return

    if not my_id or friend_id == my_id:
        emit("error_message", {"message": "That player is unavailable."})
        return

    friend_sid = users.get(friend_id)
    if not friend_sid:
        emit("error_message", {
            "message": "That player is offline. Ask them to open Gamers Arena."
        })
        return

    invitation_id = str(uuid.uuid4())
    invitations[invitation_id] = {
        "from": my_id,
        "to": friend_id,
        "game": "Tic-Tac-Toe"
    }

    socketio.emit("incoming_invite", {
        "invitation_id": invitation_id,
        "from": my_id,
        "game": "Tic-Tac-Toe"
    }, to=friend_sid)

    emit("invite_sent", {"friend_id": friend_id})


@socketio.on("accept_invite")
def accept_invite(data):
    my_id = current_user()
    invitation_id = str((data or {}).get("invitation_id", ""))
    invitation = invitations.get(invitation_id)

    if (
        not my_id
        or not invitation
        or invitation.get("to") != my_id
        or invitation.get("game") not in ("Tic-Tac-Toe", "Riddles")
    ):
        emit("error_message", {"message": "Invitation is unavailable."})
        return

    first_id = invitation["from"]
    second_id = invitation["to"]
    first_sid = users.get(first_id)
    second_sid = users.get(second_id)

    if not first_sid or not second_sid:
        invitations.pop(invitation_id, None)
        emit("error_message", {"message": "A player is offline."})
        return

    room = str(uuid.uuid4())
    game_name = invitation["game"]

    join_room(room, sid=first_sid)
    join_room(room, sid=second_sid)

    if game_name == "Tic-Tac-Toe":
        game = {
            "type": "tic",
            "players": [first_id, second_id],
            "sids": {first_id: first_sid, second_id: second_sid},
            "symbols": {first_id: "X", second_id: "O"},
            "board": [""] * 9,
            "turn": "X",
            "finished": False,
            "scores": {first_id: 0, second_id: 0},
            "round_id": str(uuid.uuid4())
        }
        games[room] = game

        for player, sid in ((first_id, first_sid), (second_id, second_sid)):
            socketio.emit("game_started", {
                "room": room,
                "symbol": game["symbols"][player],
                "opponent": second_id if player == first_id else first_id,
                "board": game["board"],
                "turn": "X",
                "scores": game["scores"]
            }, to=sid)
    else:
        questions = random.sample(RIDDLES, min(8, len(RIDDLES)))
        game = {
            "type": "riddles",
            "players": [first_id, second_id],
            "sids": {first_id: first_sid, second_id: second_sid},
            "scores": {first_id: 0, second_id: 0},
            "questions": questions,
            "question_index": 0,
            "turn": first_id,
            "wrong_first": False,
            "finished": False,
            "round_id": str(uuid.uuid4())
        }
        games[room] = game

        for player, sid in ((first_id, first_sid), (second_id, second_sid)):
            socketio.emit("riddle_game_started", {
                "room": room,
                "opponent": second_id if player == first_id else first_id,
                "turn": first_id,
                "scores": game["scores"],
                "question": questions[0][0],
                "round": 1,
                "total": len(questions)
            }, to=sid)

    invitations.pop(invitation_id, None)


@socketio.on("decline_invite")
def decline_invite(data):
    my_id = current_user()
    invitation_id = str((data or {}).get("invitation_id", ""))
    invitation = invitations.get(invitation_id)

    if not my_id or not invitation or invitation.get("to") != my_id:
        return

    sender_sid = users.get(invitation["from"])
    if sender_sid:
        socketio.emit("invite_declined", {"by": my_id}, to=sender_sid)

    invitations.pop(invitation_id, None)


@socketio.on("make_move")
def make_move(data):
    my_id = current_user()
    data = data or {}
    room = str(data.get("room", ""))
    index = data.get("index")
    game = games.get(room)

    if not game or game["type"] != "tic" or my_id not in game["players"]:
        return

    if game["finished"] or game["symbols"][my_id] != game["turn"]:
        return

    if not isinstance(index, int) or index < 0 or index > 8:
        return

    if game["board"][index]:
        return

    game["board"][index] = game["symbols"][my_id]
    winner, line = get_winner(game["board"])
    draw = not winner and all(game["board"])
    winner_id = None

    if winner:
        game["finished"] = True
        winner_id = next(
            player for player in game["players"]
            if game["symbols"][player] == winner
        )
        loser_id = next(
            player for player in game["players"]
            if player != winner_id
        )
        game["scores"][winner_id] += 1
        award_game(winner_id, "win", game["round_id"])
        award_game(loser_id, "loss", game["round_id"])
    elif draw:
        game["finished"] = True
        for player in game["players"]:
            award_game(player, "draw", game["round_id"])
    else:
        game["turn"] = "O" if game["turn"] == "X" else "X"

    socketio.emit("board_update", {
        "room": room,
        "board": game["board"],
        "turn": game["turn"],
        "players": game["players"],
        "scores": game["scores"],
        "winner": winner,
        "winner_id": winner_id,
        "winning_line": line,
        "draw": bool(draw),
        "finished": game["finished"]
    }, room=room)


@socketio.on("next_round")
def next_round(data):
    my_id = current_user()
    room = str((data or {}).get("room", ""))
    game = games.get(room)

    if not game or game["type"] != "tic":
        return

    if my_id != game["players"][0] or not game["finished"]:
        return

    game["board"] = [""] * 9
    game["turn"] = "X"
    game["finished"] = False
    game["round_id"] = str(uuid.uuid4())

    socketio.emit("round_started", {
        "room": room,
        "board": game["board"],
        "turn": "X",
        "scores": game["scores"]
    }, room=room)


@socketio.on("game_chat")
def game_chat(data):
    my_id = current_user()
    data = data or {}
    room = str(data.get("room", ""))
    message = str(data.get("message", "")).strip()[:250]
    game = games.get(room)

    if (
        not game
        or game["type"] != "tic"
        or my_id not in game["players"]
        or not message
    ):
        return

    socketio.emit("chat_message", {
        "sender": my_id,
        "message": message
    }, room=room)


@socketio.on("claim_reward")
def claim_reward(data):
    my_id = current_user()
    data = data or {}
    game_name = str(data.get("game", ""))
    result = str(data.get("result", ""))
    round_id = str(data.get("round_id", ""))[:100]

    if not my_id or game_name not in ("fruit", "riddle", "tic-tac-toe"):
        return

    if result not in ("win", "loss", "draw") or not round_id:
        return

    award_game(my_id, result, game_name + "-" + round_id)


@socketio.on("riddle_typing")
def riddle_typing(data):
    my_id = current_user()
    data = data or {}
    room = str(data.get("room", ""))
    game = games.get(room)
    if not game or game.get("type") != "riddles" or my_id not in game["players"]:
        return
    socketio.emit("riddle_typing_status", {
        "user_id": my_id,
        "typing": bool(data.get("typing"))
    }, room=room, include_self=False)


@socketio.on("submit_riddle")
def submit_riddle(data):
    my_id = current_user()
    data = data or {}
    room = str(data.get("room", ""))
    answer = str(data.get("answer", "")).strip()[:100]
    game = games.get(room)

    if (
        not game or game.get("type") != "riddles"
        or my_id not in game["players"]
        or game["finished"] or game["turn"] != my_id
        or not answer
    ):
        return

    question, correct_answer = game["questions"][game["question_index"]]
    is_correct = answer.casefold() == correct_answer.casefold()
    opponent = next(player for player in game["players"] if player != my_id)

    # Notify both players with the question and the answer just submitted.
    socketio.emit("riddle_answer_notice", {
        "room": room,
        "question": question,
        "answer": answer,
        "by": my_id,
        "correct": is_correct
    }, room=room)

    if is_correct:
        game["scores"][my_id] += 1
        game["question_index"] += 1
        game["wrong_first"] = False
        if game["question_index"] >= len(game["questions"]):
            game["finished"] = True
            first_score = game["scores"][game["players"][0]]
            second_score = game["scores"][game["players"][1]]
            winner = None
            if first_score != second_score:
                winner = game["players"][0] if first_score > second_score else game["players"][1]
                loser = next(player for player in game["players"] if player != winner)
                award_game(winner, "win", game["round_id"] + "-winner")
                award_game(loser, "loss", game["round_id"] + "-loser")
            else:
                for player in game["players"]:
                    award_game(player, "draw", game["round_id"] + "-" + player)

            socketio.emit("riddle_game_over", {
                "room": room,
                "scores": game["scores"],
                "winner": winner,
                "draw": winner is None
            }, room=room)
            return

        # Alternate who gets the first attempt on the next question.
        game["turn"] = opponent if game["players"].index(my_id) == 0 else game["players"][0]
        next_question = game["questions"][game["question_index"]][0]
        payload = {
            "room": room,
            "question": next_question,
            "round": game["question_index"] + 1,
            "total": len(game["questions"]),
            "turn": game["turn"],
            "scores": game["scores"],
            "result": "correct",
            "answer": correct_answer
        }
    else:
        if not game["wrong_first"]:
            game["wrong_first"] = True
            game["turn"] = opponent
            payload = {
                "room": room,
                "question": question,
                "round": game["question_index"] + 1,
                "total": len(game["questions"]),
                "turn": game["turn"],
                "scores": game["scores"],
                "result": "wrong_try_opponent",
                "answer": correct_answer
            }
        else:
            game["question_index"] += 1
            game["wrong_first"] = False
            if game["question_index"] >= len(game["questions"]):
                game["finished"] = True
                first_score = game["scores"][game["players"][0]]
                second_score = game["scores"][game["players"][1]]
                winner = None
                if first_score != second_score:
                    winner = game["players"][0] if first_score > second_score else game["players"][1]
                    loser = next(player for player in game["players"] if player != winner)
                    award_game(winner, "win", game["round_id"] + "-winner")
                    award_game(loser, "loss", game["round_id"] + "-loser")
                else:
                    for player in game["players"]:
                        award_game(player, "draw", game["round_id"] + "-" + player)
                socketio.emit("riddle_game_over", {
                    "room": room,
                    "scores": game["scores"],
                    "winner": winner,
                    "draw": winner is None
                }, room=room)
                return

            next_question = game["questions"][game["question_index"]][0]
            game["turn"] = game["players"][game["question_index"] % 2]
            payload = {
                "room": room,
                "question": next_question,
                "round": game["question_index"] + 1,
                "total": len(game["questions"]),
                "turn": game["turn"],
                "scores": game["scores"],
                "result": "both_wrong",
                "answer": correct_answer
            }

    socketio.emit("riddle_update", payload, room=room)


@socketio.on("disconnect")
def disconnect():
    my_id = sid_to_user.pop(request.sid, None)

    if my_id and users.get(my_id) == request.sid:
        users.pop(my_id, None)

    for invitation_id, invitation in list(invitations.items()):
        if my_id in (invitation["from"], invitation["to"]):
            invitations.pop(invitation_id, None)

    for room, game in list(games.items()):
        if my_id in game["players"]:
            for player in game["players"]:
                if player != my_id and users.get(player):
                    socketio.emit(
                        "opponent_disconnected",
                        {"user_id": my_id},
                        to=users[player]
                    )
            games.pop(room, None)


if __name__ == "__main__":
    socketio.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000))
    )
