
import os
import random
import string
import uuid
import json
import urllib.request
import urllib.error
from threading import Lock

from flask import Flask, request, send_from_directory
from flask_socketio import SocketIO, emit, join_room

app = Flask(__name__, static_folder="static")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-secret")

socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
MINI_APP_URL = os.environ.get(
    "MINI_APP_URL",
    "https://gamers-arena-7.onrender.com"
)

users = {}
sid_to_user = {}
invitations = {}
games = {}
webhook_lock = Lock()
webhook_configured = False

WIN_LINES = [
    [0, 1, 2], [3, 4, 5], [6, 7, 8],
    [0, 3, 6], [1, 4, 7], [2, 5, 8],
    [0, 4, 8], [2, 4, 6]
]


def telegram_api(method, payload):
    if not BOT_TOKEN:
        return None

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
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

        webhook_url = MINI_APP_URL.rstrip("/") + "/telegram-webhook"

        result = telegram_api("setWebhook", {
            "url": webhook_url
        })

        if result and result.get("ok"):
            webhook_configured = True
            print("Telegram webhook configured.")
        else:
            print("Telegram webhook configuration failed.")


@app.before_request
def setup_bot_webhook():
    if request.path != "/telegram-webhook":
        configure_webhook()


@app.route("/")
def home():
    return send_from_directory("static", "index.html")


@app.route("/health")
def health():
    return {"status": "ok"}


@app.route("/telegram-webhook", methods=["POST"])
def telegram_webhook():
    update = request.get_json(silent=True) or {}
    message = update.get("message") or update.get("edited_message")

    if not message:
        return {"ok": True}

    text = (message.get("text") or "").strip()
    chat_id = message.get("chat", {}).get("id")

    if not chat_id:
        return {"ok": True}

    if text.startswith("/start"):
        telegram_api("sendMessage", {
            "chat_id": chat_id,
            "text": (
                "Welcome to Gamers Arena! 🎮\n\n"
                "Get ready to challenge your friends, "
                "play exciting games, earn points and "
                "climb the scoreboard!\n\n"
                "Tap below to enter the arena and start playing."
            ),
            "reply_markup": {
                "inline_keyboard": [[
                    {
                        "text": "🎮 Open Mini App",
                        "web_app": {"url": MINI_APP_URL}
                    }
                ]]
            }
        })

    return {"ok": True}


def make_user_id():
    while True:
        user_id = "GA" + "".join(
            random.choices(string.digits, k=6)
        )
        if user_id not in users:
            return user_id


def get_user():
    from flask import request as flask_request
    return sid_to_user.get(flask_request.sid)


def get_winner(board):
    for line in WIN_LINES:
        a, b, c = line
        if board[a] and board[a] == board[b] == board[c]:
            return board[a], line
    return None, None


@app.route("/bot-status")
def bot_status():
    return {
        "bot_configured": bool(BOT_TOKEN),
        "mini_app_url": MINI_APP_URL
    }


@socketio.on("connect")
def socket_connected():
    print("Game player connected:", request.sid)


@socketio.on("register")
def register(data):
    requested = str((data or {}).get("user_id", "")).upper().strip()

    if requested not in users or not requested.startswith("GA") or len(requested) != 8:
        user_id = make_user_id()
    else:
        user_id = requested

    old_id = sid_to_user.get(request.sid)
    if old_id and users.get(old_id) == request.sid:
        users.pop(old_id, None)

    users[user_id] = request.sid
    sid_to_user[request.sid] = user_id

    emit("registered", {"user_id": user_id})


@socketio.on("connect_friend")
def connect_friend(data):
    my_id = get_user()
    friend_id = str((data or {}).get("friend_id", "")).upper().strip()

    if not my_id or friend_id == my_id:
        emit("friend_not_found", {"message": "Invalid friend ID."})
        return

    if friend_id not in users:
        emit("friend_not_found", {"message": "Friend is offline or not found."})
        return

    emit("friend_found", {"friend_id": friend_id})


@socketio.on("send_invite")
def send_invite(data):
    my_id = get_user()
    data = data or {}
    friend_id = str(data.get("friend_id", "")).upper().strip()

    if not my_id or friend_id not in users or friend_id == my_id:
        emit("error_message", {"message": "That player is unavailable."})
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
    }, to=users[friend_id])

    emit("invite_sent", {"friend_id": friend_id})


@socketio.on("accept_invite")
def accept_invite(data):
    my_id = get_user()
    invitation_id = str((data or {}).get("invitation_id", ""))
    invitation = invitations.get(invitation_id)

    if not my_id or not invitation or invitation["to"] != my_id:
        emit("error_message", {"message": "Invitation is no longer available."})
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

    games[room] = {
        "players": [first_id, second_id],
        "sids": {first_id: first_sid, second_id: second_sid},
        "symbols": {first_id: "X", second_id: "O"},
        "board": [""] * 9,
        "turn": "X",
        "finished": False,
        "scores": {first_id: 0, second_id: 0}
    }

    join_room(room, sid=first_sid)
    join_room(room, sid=second_sid)

    for player, sid in [(first_id, first_sid), (second_id, second_sid)]:
        socketio.emit("game_started", {
            "room": room,
            "symbol": games[room]["symbols"][player],
            "opponent": second_id if player == first_id else first_id,
            "board": games[room]["board"],
            "turn": "X",
            "scores": games[room]["scores"]
        }, to=sid)

    invitations.pop(invitation_id, None)


@socketio.on("decline_invite")
def decline_invite(data):
    my_id = get_user()
    invitation_id = str((data or {}).get("invitation_id", ""))
    invitation = invitations.get(invitation_id)

    if not my_id or not invitation or invitation["to"] != my_id:
        return

    sender_sid = users.get(invitation["from"])
    if sender_sid:
        socketio.emit("invite_declined", {"by": my_id}, to=sender_sid)

    invitations.pop(invitation_id, None)


@socketio.on("make_move")
def make_move(data):
    my_id = get_user()
    data = data or {}
    room = str(data.get("room", ""))
    index = data.get("index")
    game = games.get(room)

    if not my_id or not game or my_id not in game["players"]:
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
            p for p in game["players"]
            if game["symbols"][p] == winner
        )
        game["scores"][winner_id] += 1
    elif draw:
        game["finished"] = True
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
    my_id = get_user()
    room = str((data or {}).get("room", ""))
    game = games.get(room)

    if not my_id or not game or my_id != game["players"][0]:
        return

    if not game["finished"]:
        return

    game["board"] = [""] * 9
    game["turn"] = "X"
    game["finished"] = False

    socketio.emit("round_started", {
        "room": room,
        "board": game["board"],
        "turn": "X",
        "scores": game["scores"]
    }, room=room)


@socketio.on("game_chat")
def game_chat(data):
    my_id = get_user()
    data = data or {}
    room = str(data.get("room", ""))
    message = str(data.get("message", "")).strip()[:250]
    game = games.get(room)

    if not my_id or not game or my_id not in game["players"] or not message:
        return

    socketio.emit("chat_message", {
        "sender": my_id,
        "message": message
    }, room=room)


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
    port = int(os.environ.get("PORT", 10000))
    socketio.run(app, host="0.0.0.0", port=port)
