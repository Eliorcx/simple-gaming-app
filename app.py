
import os
import random
import string
from flask import Flask, send_from_directory, request
from flask_socketio import SocketIO, emit, join_room

app = Flask(__name__, static_folder="static")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "game-zone-secret")

socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

users = {}
sid_to_user = {}
invitations = {}
games = {}
boards = ["", "", "", "", "", "", "", "", ""]

def new_id():
    while True:
        uid = "GA" + "".join(random.choices(string.digits, k=6))
        if uid not in users:
            return uid

@app.route("/")
def home():
    return send_from_directory("static", "index.html")

@app.route("/health")
def health():
    return {"status": "ok"}

@socketio.on("register")
def register(data):
    uid = str(data.get("id", "")).strip().upper()

    if not uid.startswith("GA") or len(uid) != 8:
        uid = new_id()

    users.setdefault(uid, {"sid": None})
    users[uid]["sid"] = request.sid
    sid_to_user[request.sid] = uid

    emit("registered", {"id": uid})

@socketio.on("connect_friend")
def connect_friend(data):
    sender = sid_to_user.get(request.sid)
    target = str(data.get("id", "")).strip().upper()

    if not sender:
        return

    if sender == target:
        emit("error_message", {"message": "You cannot connect to yourself."})
        return

    if target not in users or not users[target]["sid"]:
        emit("error_message", {"message": "Friend is not online."})
        return

    emit("friend_found", {"id": target})

@socketio.on("send_invite")
def send_invite(data):
    sender = sid_to_user.get(request.sid)
    target = str(data.get("id", "")).strip().upper()
    game = str(data.get("game", "Tic-Tac-Toe"))

    if not sender or target not in users or not users[target]["sid"]:
        emit("error_message", {"message": "Friend is offline."})
        return

    if sender == target:
        emit("error_message", {"message": "You cannot invite yourself."})
        return

    invite = {
        "from": sender,
        "to": target,
        "game": game
    }

    invitations[target] = invite

    socketio.emit(
        "incoming_invite",
        invite,
        to=users[target]["sid"]
    )

    emit("invite_sent", {"message": "Invitation sent!"})

@socketio.on("accept_invite")
def accept_invite(data):
    target = sid_to_user.get(request.sid)
    if not target:
        return

    invite = invitations.pop(target, None)
    if not invite:
        emit("error_message", {"message": "Invitation expired."})
        return

    sender = invite["from"]
    if sender not in users or not users[sender]["sid"]:
        emit("error_message", {"message": "Friend is offline."})
        return

    room = "ROOM_" + "".join(
        random.choices(string.ascii_uppercase + string.digits, k=10)
    )

    game_data = {
        "room": room,
        "players": [sender, target],
        "game": invite["game"],
        "board": [""] * 9,
        "turn": sender,
        "round": 1,
        "scores": {sender: 0, target: 0}
    }

    games[room] = game_data

    join_room(room)
    socketio.server.enter_room(users[sender]["sid"], room)

    socketio.emit("game_started", {
        "room": room,
        "game": invite["game"],
        "players": [sender, target],
        "your_id": sender,
        "round": 1,
        "turn": sender
    }, to=users[sender]["sid"])

    emit("game_started", {
        "room": room,
        "game": invite["game"],
        "players": [sender, target],
        "your_id": target,
        "round": 1,
        "turn": sender
    })

@socketio.on("decline_invite")
def decline_invite():
    target = sid_to_user.get(request.sid)
    if target:
        invite = invitations.pop(target, None)
        if invite and invite["from"] in users:
            sid = users[invite["from"]]["sid"]
            if sid:
                socketio.emit("invite_declined", {}, to=sid)

@socketio.on("make_move")
def make_move(data):
    uid = sid_to_user.get(request.sid)
    room = data.get("room")
    game = games.get(room)

    if not game or uid not in game["players"]:
        return

    if game["turn"] != uid:
        emit("error_message", {"message": "Wait for your turn."})
        return

    index = data.get("index")
    if not isinstance(index, int) or not 0 <= index <= 8:
        return

    if game["board"][index]:
        return

    game["board"][index] = "X" if uid == game["players"][0] else "O"

    board = game["board"]
    lines = [
        (0,1,2), (3,4,5), (6,7,8),
        (0,3,6), (1,4,7), (2,5,8),
        (0,4,8), (2,4,6)
    ]

    winner = None
    winning_line = None

    for line in lines:
        a, b, c = line
        if board[a] and board[a] == board[b] == board[c]:
            winner = uid
            winning_line = list(line)
            break

    draw = not winner and all(board)

    if winner:
        game["scores"][uid] += 1
    elif draw:
        game["scores"]["draws"] = game["scores"].get("draws", 0) + 1

    game["turn"] = game["players"][1] if uid == game["players"][0] else game["players"][0]

    socketio.emit("board_update", {
        "board": board,
        "turn": game["turn"],
        "winner": winner,
        "winning_line": winning_line,
        "draw": bool(draw),
        "scores": game["scores"]
    }, to=room)

@socketio.on("next_round")
def next_round(data):
    uid = sid_to_user.get(request.sid)
    game = games.get(data.get("room"))

    if not game or uid not in game["players"]:
        return

    if not any(game["board"]):
        return

    game["board"] = [""] * 9
    game["round"] += 1
    game["turn"] = game["players"][0]

    socketio.emit("round_started", {
        "board": game["board"],
        "round": game["round"],
        "turn": game["turn"]
    }, to=game["room"])

@socketio.on("disconnect")
def disconnect():
    uid = sid_to_user.pop(request.sid, None)

    if uid and uid in users:
        users[uid]["sid"] = None

if __name__ == "__main__":
    socketio.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000))
    )
