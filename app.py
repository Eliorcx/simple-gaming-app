
import os
import random
import string

from flask import Flask, send_from_directory
from flask_socketio import SocketIO, emit, join_room

app = Flask(__name__, static_folder="static")
app.config["SECRET_KEY"] = os.environ.get(
    "SECRET_KEY", "game-zone-secret"
)

socketio = SocketIO(
    app,
    cors_allowed_origins="*",
    async_mode="threading"
)

users = {}
sid_to_user = {}
invitations = {}
games = {}


def new_id():
    while True:
        uid = "GA" + "".join(
            random.choices(string.digits, k=6)
        )
        if uid not in users:
            return uid


def get_user_id(data):
    data = data or {}
    return str(
        data.get("user_id") or data.get("id") or ""
    ).strip().upper()


def get_friend_id(data):
    data = data or {}
    return str(
        data.get("friend_id") or data.get("id") or ""
    ).strip().upper()


def get_player_symbol(game, uid):
    return "X" if uid == game["players"][0] else "O"


def find_player_game(uid, room=None):
    if room:
        game = games.get(room)
        if game and uid in game["players"]:
            return game

    for game in games.values():
        if uid in game["players"]:
            return game

    return None


@app.route("/")
def home():
    return send_from_directory("static", "index.html")


@app.route("/health")
def health():
    return {"status": "ok"}


@socketio.on("register")
def register(data):
    uid = get_user_id(data)

    if not uid.startswith("GA") or len(uid) != 8:
        uid = new_id()

    # Remove an old socket mapping if this user reconnects.
    old_sid = users.get(uid, {}).get("sid")

    if old_sid:
        sid_to_user.pop(old_sid, None)

    users.setdefault(uid, {})
    users[uid]["sid"] = request_sid = __import__(
        "flask"
    ).request.sid

    sid_to_user[request_sid] = uid

    emit("registered", {
        "id": uid,
        "user_id": uid
    })


@socketio.on("connect_friend")
def connect_friend(data):
    sender = sid_to_user.get(__import__("flask").request.sid)
    target = get_friend_id(data)

    if not sender:
        return

    if not target:
        emit("error_message", {
            "message": "Enter a valid Special User ID."
        })
        return

    if sender == target:
        emit("error_message", {
            "message": "You cannot connect to yourself."
        })
        return

    if target not in users or not users[target].get("sid"):
        emit("friend_not_found", {
            "message": "Friend is not online."
        })
        return

    emit("friend_found", {
        "id": target,
        "user_id": target
    })


@socketio.on("send_invite")
def send_invite(data):
    sender = sid_to_user.get(__import__("flask").request.sid)
    target = get_friend_id(data)
    data = data or {}

    game_name = str(
        data.get("game", "Tic-Tac-Toe")
    )

    if game_name != "Tic-Tac-Toe":
        emit("error_message", {
            "message": "Only Tic-Tac-Toe multiplayer is currently available."
        })
        return

    if not sender or sender == target:
        emit("error_message", {
            "message": "Invalid invitation."
        })
        return

    if target not in users or not users[target].get("sid"):
        emit("error_message", {
            "message": "Friend is offline."
        })
        return

    if target in invitations:
        emit("error_message", {
            "message": "Your friend already has a pending invitation."
        })
        return

    invite = {
        "from": sender,
        "to": target,
        "game": game_name
    }

    invitations[target] = invite

    socketio.emit(
        "incoming_invite",
        invite,
        to=users[target]["sid"]
    )

    emit("invite_sent", {
        "message": "Invitation sent!"
    })


@socketio.on("accept_invite")
def accept_invite(data=None):
    target = sid_to_user.get(__import__("flask").request.sid)

    if not target:
        return

    invite = invitations.pop(target, None)

    if not invite:
        emit("error_message", {
            "message": "Invitation expired."
        })
        return

    sender = invite["from"]

    if sender not in users or not users[sender].get("sid"):
        emit("error_message", {
            "message": "Friend is offline."
        })
        return

    room = "ROOM_" + "".join(
        random.choices(
            string.ascii_uppercase + string.digits,
            k=12
        )
    )

    game = {
        "room": room,
        "players": [sender, target],
        "game": "Tic-Tac-Toe",
        "board": [""] * 9,
        "turn": sender,
        "round": 1,
        "finished": False,
        "scores": {
            sender: 0,
            target: 0,
            "draws": 0
        }
    }

    games[room] = game

    # Put both players in the same Socket.IO room.
    join_room(room)

    sender_sid = users[sender]["sid"]
    socketio.server.enter_room(
        sender_sid,
        room,
        namespace="/"
    )

    for player in game["players"]:
        player_sid = users[player]["sid"]

        socketio.emit(
            "game_started",
            {
                "room": room,
                "game": game["game"],
                "players": game["players"],
                "your_id": player,
                "symbol": get_player_symbol(game, player),
                "round": 1,
                "turn": "X"
            },
            to=player_sid
        )


@socketio.on("decline_invite")
def decline_invite(data=None):
    target = sid_to_user.get(__import__("flask").request.sid)

    if not target:
        return

    invite = invitations.pop(target, None)

    if invite:
        sender = invite["from"]

        if sender in users and users[sender].get("sid"):
            socketio.emit(
                "invite_declined",
                {},
                to=users[sender]["sid"]
            )


@socketio.on("make_move")
def make_move(data):
    uid = sid_to_user.get(__import__("flask").request.sid)
    data = data or {}

    if not uid:
        return

    game = find_player_game(uid, data.get("room"))

    if not game:
        emit("error_message", {
            "message": "Game not found."
        })
        return

    if game["finished"]:
        emit("error_message", {
            "message": "This round has already finished."
        })
        return

    if game["turn"] != uid:
        emit("error_message", {
            "message": "Wait for your turn."
        })
        return

    index = data.get("index")

    if type(index) is not int or not 0 <= index <= 8:
        return

    if game["board"][index]:
        return

    symbol = get_player_symbol(game, uid)
    game["board"][index] = symbol

    board = game["board"]

    lines = [
        (0, 1, 2),
        (3, 4, 5),
        (6, 7, 8),
        (0, 3, 6),
        (1, 4, 7),
        (2, 5, 8),
        (0, 4, 8),
        (2, 4, 6)
    ]

    winning_line = None

    for line in lines:
        a, b, c = line

        if (
            board[a]
            and board[a] == board[b] == board[c]
        ):
            winning_line = list(line)
            break

    winner_id = uid if winning_line else None
    draw = not winner_id and all(board)

    if winner_id:
        game["finished"] = True
        game["scores"][uid] += 1

    elif draw:
        game["finished"] = True
        game["scores"]["draws"] += 1

    else:
        other_player = (
            game["players"][1]
            if uid == game["players"][0]
            else game["players"][0]
        )
        game["turn"] = other_player

    turn_symbol = (
        get_player_symbol(game, game["turn"])
        if not game["finished"]
        else None
    )

    socketio.emit(
        "board_update",
        {
            "room": game["room"],
            "board": board,
            "players": game["players"],
            "turn": turn_symbol,
            "winner": symbol if winner_id else None,
            "winner_id": winner_id,
            "winning_line": winning_line,
            "draw": bool(draw),
            "scores": game["scores"],
            "round": game["round"]
        },
        to=game["room"]
    )


@socketio.on("next_round")
def next_round(data=None):
    uid = sid_to_user.get(__import__("flask").request.sid)
    data = data or {}

    if not uid:
        return

    game = find_player_game(uid, data.get("room"))

    if not game:
        return

    # Only the first player can start the next round.
    if uid != game["players"][0]:
        return

    # A round must be completed before it can restart.
    if not game["finished"]:
        return

    game["board"] = [""] * 9
    game["round"] += 1
    game["turn"] = game["players"][0]
    game["finished"] = False

    socketio.emit(
        "round_started",
        {
            "room": game["room"],
            "board": game["board"],
            "players": game["players"],
            "round": game["round"],
            "turn": "X",
            "scores": game["scores"]
        },
        to=game["room"]
    )


@socketio.on("disconnect")
def disconnect():
    uid = sid_to_user.pop(__import__("flask").request.sid, None)

    if uid and uid in users:
        users[uid]["sid"] = None

    # Remove invitations involving the disconnected user.
    for target, invite in list(invitations.items()):
        if target == uid or invite["from"] == uid:
            invitations.pop(target, None)


if __name__ == "__main__":
    socketio.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000))
    )
