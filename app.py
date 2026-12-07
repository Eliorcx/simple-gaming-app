import os
import random
import string
import uuid

from flask import Flask, send_from_directory
from flask_socketio import SocketIO, emit, join_room

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-secret-key")

socketio = SocketIO(
    app,
    cors_allowed_origins="*",
    async_mode="threading"
)

# Temporary in-memory storage
users = {}
sid_to_user = {}
invitations = {}
games = {}


@app.route("/")
def home():
    return send_from_directory("static", "index.html")


def generate_user_id():
    while True:
        user_id = "GA" + "".join(
            random.choices(string.digits, k=6)
        )
        if user_id not in users:
            return user_id


def get_user_id():
    return sid_to_user.get(request_sid())


def request_sid():
    from flask import request
    return request.sid


def get_game(room):
    return games.get(room)


def winning_line(board):
    lines = [
        [0, 1, 2],
        [3, 4, 5],
        [6, 7, 8],
        [0, 3, 6],
        [1, 4, 7],
        [2, 5, 8],
        [0, 4, 8],
        [2, 4, 6]
    ]

    for line in lines:
        a, b, c = line
        if board[a] and board[a] == board[b] == board[c]:
            return line

    return None


def send_board(room):
    game = games.get(room)

    if not game:
        return

    line = winning_line(game["board"])
    winner = None
    draw = False

    if line:
        winner = game["board"][line[0]]
    elif all(game["board"]):
        draw = True

    socketio.emit(
        "board_update",
        {
            "room": room,
            "board": game["board"],
            "turn": game["turn"],
            "winner": winner,
            "winning_line": line,
            "draw": draw,
            "scores": game["scores"],
            "players": game["players"]
        },
        room=room
    )


@socketio.on("connect")
def connected():
    print("Socket connected")


@socketio.on("register")
def register(data):
    data = data or {}

    requested_id = str(data.get("user_id", "")).strip().upper()

    if requested_id in users:
        user_id = requested_id
    else:
        user_id = generate_user_id()

    users[user_id] = {
        "sid": request_sid(),
        "online": True
    }

    sid_to_user[request_sid()] = user_id

    emit("registered", {
        "user_id": user_id
    })

    print("Registered:", user_id)


@socketio.on("connect_friend")
def connect_friend(data):
    data = data or {}

    friend_id = str(data.get("friend_id", "")).strip().upper()

    if friend_id in users and users[friend_id]["online"]:
        emit("friend_found", {
            "friend_id": friend_id
        })
    else:
        emit("friend_not_found", {
            "message": "Friend not found or currently offline."
        })


@socketio.on("send_invite")
def send_invite(data):
    data = data or {}

    sender_id = get_user_id()
    friend_id = str(data.get("friend_id", "")).strip().upper()

    if not sender_id:
        emit("error_message", {"message": "Please reconnect first."})
        return

    if friend_id not in users or not users[friend_id]["online"]:
        emit("error_message", {"message": "That player is offline."})
        return

    if friend_id == sender_id:
        emit("error_message", {"message": "You cannot invite yourself."})
        return

    invitation_id = str(uuid.uuid4())

    invitations[invitation_id] = {
        "from": sender_id,
        "to": friend_id,
        "sender_sid": request_sid(),
        "receiver_sid": users[friend_id]["sid"],
        "game": data.get("game", "Tic-Tac-Toe")
    }

    socketio.emit(
        "incoming_invite",
        {
            "invitation_id": invitation_id,
            "from": sender_id,
            "game": invitations[invitation_id]["game"]
        },
        to=users[friend_id]["sid"]
    )

    emit("invite_sent", {
        "friend_id": friend_id
    })


@socketio.on("accept_invite")
def accept_invite(data):
    data = data or {}

    invitation_id = data.get("invitation_id")
    invitation = invitations.pop(invitation_id, None)

    if not invitation:
        emit("error_message", {"message": "Invitation expired."})
        return

    if invitation["receiver_sid"] != request_sid():
        emit("error_message", {"message": "This invitation is not yours."})
        return

    sender_id = invitation["from"]
    receiver_id = invitation["to"]

    room = str(uuid.uuid4())

    sender_sid = invitation["sender_sid"]
    receiver_sid = invitation["receiver_sid"]

    join_room(room, sid=sender_sid)
    join_room(room, sid=receiver_sid)

    games[room] = {
        "players": [sender_id, receiver_id],
        "sids": [sender_sid, receiver_sid],
        "symbols": {
            sender_id: "X",
            receiver_id: "O"
        },
        "board": [""] * 9,
        "turn": "X",
        "scores": {
            sender_id: 0,
            receiver_id: 0
        },
        "round_over": False
    }

    socketio.emit(
        "game_started",
        {
            "room": room,
            "symbol": "X",
            "opponent": receiver_id,
            "turn": "X",
            "scores": games[room]["scores"]
        },
        to=sender_sid
    )

    socketio.emit(
        "game_started",
        {
            "room": room,
            "symbol": "O",
            "opponent": sender_id,
            "turn": "X",
            "scores": games[room]["scores"]
        },
        to=receiver_sid
    )

    print("Game started:", room)


@socketio.on("decline_invite")
def decline_invite(data):
    data = data or {}

    invitation_id = data.get("invitation_id")
    invitation = invitations.pop(invitation_id, None)

    if not invitation:
        return

    if invitation["receiver_sid"] != request_sid():
        return

    socketio.emit(
        "invite_declined",
        {
            "by": invitation["to"]
        },
        to=invitation["sender_sid"]
    )


@socketio.on("make_move")
def make_move(data):
    data = data or {}

    room = data.get("room")
    index = data.get("index")

    game = games.get(room)

    if not game or game["round_over"]:
        return

    if not isinstance(index, int) or index < 0 or index > 8:
        return

    user_id = get_user_id()

    if user_id not in game["players"]:
        return

    symbol = game["symbols"][user_id]

    if symbol != game["turn"]:
        return

    if game["board"][index]:
        return

    game["board"][index] = symbol

    line = winning_line(game["board"])

    if line:
        game["round_over"] = True
        game["scores"][user_id] += 1

    elif all(game["board"]):
        game["round_over"] = True

    else:
        game["turn"] = "O" if game["turn"] == "X" else "X"

    send_board(room)


@socketio.on("next_round")
def next_round(data):
    data = data or {}

    room = data.get("room")
    game = games.get(room)

    if not game:
        return

    if request_sid() != game["sids"][0]:
        return

    if not game["round_over"]:
        return

    game["board"] = [""] * 9
    game["round_over"] = False

    game["turn"] = (
        "O" if game["turn"] == "X" else "X"
    )

    socketio.emit(
        "round_started",
        {
            "room": room,
            "board": game["board"],
            "turn": game["turn"],
            "scores": game["scores"]
        },
        room=room
    )


@socketio.on("disconnect")
def disconnected():
    sid = request_sid()
    user_id = sid_to_user.pop(sid, None)

    if user_id and user_id in users:
        users[user_id]["online"] = False

    for room, game in list(games.items()):
        if sid in game["sids"]:
            socketio.emit(
                "opponent_disconnected",
                {},
                room=room
            )

            games.pop(room, None)

    print("Socket disconnected:", user_id)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))

    socketio.run(
        app,
        host="0.0.0.0",
        port=port,
        allow_unsafe_werkzeug=True
        )
