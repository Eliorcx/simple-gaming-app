import os
import random
import string
import uuid

from flask import Flask, send_from_directory, request
from flask_socketio import SocketIO, emit, join_room

app = Flask(__name__, static_folder="static")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "gamers-arena-secret")

socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

users = {}       # Special ID -> current socket session
sid_to_user = {} # Socket session -> Special ID
invitations = {} # Invitation ID -> invitation data
games = {}       # Room ID -> game data


def make_user_id():
    while True:
        user_id = "GA" + "".join(random.choices(string.digits, k=6))
        if user_id not in users:
            return user_id


def get_user():
    return sid_to_user.get(request.sid)


def get_game(room):
    return games.get(room)


@app.route("/")
def home():
    return send_from_directory("static", "index.html")


@app.route("/health")
def health():
    return {"status": "ok"}


@socketio.on("register")
def register(data):
    requested_id = str((data or {}).get("user_id", "")).upper().strip()

    if not requested_id.startswith("GA") or len(requested_id) != 8:
        requested_id = make_user_id()

    # Do not let another active session take an ID.
    existing_sid = users.get(requested_id)
    if existing_sid and existing_sid != request.sid:
        emit("registered", {
            "user_id": make_user_id(),
            "error": "A new Special User ID was created."
        })
        return

    old_id = sid_to_user.get(request.sid)
    if old_id and users.get(old_id) == request.sid:
        users.pop(old_id, None)

    users[requested_id] = request.sid
    sid_to_user[request.sid] = requested_id

    emit("registered", {"user_id": requested_id})


@socketio.on("connect_friend")
def connect_friend(data):
    my_id = get_user()
    friend_id = str((data or {}).get("friend_id", "")).upper().strip()

    if not my_id:
        emit("error_message", {"message": "Please refresh and try again."})
        return

    if friend_id == my_id:
        emit("friend_not_found", {"message": "You cannot connect to yourself."})
        return

    friend_sid = users.get(friend_id)

    if not friend_sid:
        emit("friend_not_found", {"message": "Friend not found or offline."})
        return

    emit("friend_found", {"friend_id": friend_id})


@socketio.on("send_invite")
def send_invite(data):
    my_id = get_user()
    data = data or {}
    friend_id = str(data.get("friend_id", "")).upper().strip()
    game_name = str(data.get("game", "Tic-Tac-Toe"))

    if not my_id:
        emit("error_message", {"message": "Please refresh and try again."})
        return

    if game_name != "Tic-Tac-Toe":
        emit("error_message", {"message": "Only Tic-Tac-Toe supports multiplayer right now."})
        return

    friend_sid = users.get(friend_id)

    if not friend_sid or friend_id == my_id:
        emit("error_message", {"message": "That friend is not available."})
        return

    invitation_id = str(uuid.uuid4())

    invitations[invitation_id] = {
        "from": my_id,
        "to": friend_id,
        "game": game_name
    }

    socketio.emit("incoming_invite", {
        "invitation_id": invitation_id,
        "from": my_id,
        "game": game_name
    }, to=friend_sid)

    emit("invite_sent", {"friend_id": friend_id})


@socketio.on("accept_invite")
def accept_invite(data):
    my_id = get_user()
    invitation_id = str((data or {}).get("invitation_id", ""))
    invitation = invitations.get(invitation_id)

    if not my_id or not invitation or invitation["to"] != my_id:
        emit("error_message", {"message": "This invitation is no longer available."})
        return

    first_id = invitation["from"]
    second_id = invitation["to"]
    first_sid = users.get(first_id)
    second_sid = users.get(second_id)

    if not first_sid or not second_sid:
        invitations.pop(invitation_id, None)
        emit("error_message", {"message": "One player is offline."})
        return

    room = str(uuid.uuid4())
    games[room] = {
        "players": [first_id, second_id],
        "sids": {first_id: first_sid, second_id: second_sid},
        "symbols": {first_id: "X", second_id: "O"},
        "board": [""] * 9,
        "turn": "X",
        "finished": False,
        "scores": {first_id: 0, second_id: 0},
        "round": 1
    }

    join_room(room, sid=first_sid)
    join_room(room, sid=second_sid)

    for player_id, player_sid in [(first_id, first_sid), (second_id, second_sid)]:
        socketio.emit("game_started", {
            "room": room,
            "players": [first_id, second_id],
            "symbol": games[room]["symbols"][player_id],
            "opponent": second_id if player_id == first_id else first_id,
            "board": games[room]["board"],
            "turn": "X",
            "scores": games[room]["scores"],
            "round": 1
        }, to=player_sid)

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


WIN_LINES = [
    [0, 1, 2], [3, 4, 5], [6, 7, 8],
    [0, 3, 6], [1, 4, 7], [2, 5, 8],
    [0, 4, 8], [2, 4, 6]
]


def check_winner(board):
    for line in WIN_LINES:
        a, b, c = line
        if board[a] and board[a] == board[b] == board[c]:
            return board[a], line
    return None, None


@socketio.on("make_move")
def make_move(data):
    my_id = get_user()
    data = data or {}
    room = str(data.get("room", ""))
    index = data.get("index")

    game = get_game(room)

    if not my_id or not game or my_id not in game["players"]:
        emit("error_message", {"message": "Game not found."})
        return

    if game["finished"] or game["symbols"][my_id] != game["turn"]:
        return

    if not isinstance(index, int) or index < 0 or index > 8:
        return

    if game["board"][index]:
        return

    symbol = game["symbols"][my_id]
    game["board"][index] = symbol

    winner, winning_line = check_winner(game["board"])
    draw = not winner and all(game["board"])

    if winner or draw:
        game["finished"] = True
        if winner:
            winner_id = next(
                player for player in game["players"]
                if game["symbols"][player] == winner
            )
            game["scores"][winner_id] += 1
        else:
            winner_id = None
    else:
        winner_id = None
        game["turn"] = "O" if game["turn"] == "X" else "X"

    socketio.emit("board_update", {
        "room": room,
        "board": game["board"],
        "turn": game["turn"],
        "players": game["players"],
        "scores": game["scores"],
        "winner": winner,
        "winner_id": winner_id,
        "winning_line": winning_line,
        "draw": bool(draw),
        "finished": game["finished"]
    }, room=room)


@socketio.on("next_round")
def next_round(data):
    my_id = get_user()
    room = str((data or {}).get("room", ""))
    game = get_game(room)

    if not my_id or not game or my_id != game["players"][0]:
        return

    if not game["finished"]:
        return

    game["board"] = [""] * 9
    game["turn"] = "X"
    game["finished"] = False
    game["round"] += 1

    socketio.emit("round_started", {
        "room": room,
        "board": game["board"],
        "turn": "X",
        "scores": game["scores"],
        "round": game["round"]
    }, room=room)


@socketio.on("disconnect")
def disconnect():
    my_id = sid_to_user.pop(request.sid, None)

    if my_id and users.get(my_id) == request.sid:
        users.pop(my_id, None)

    # Remove invitations involving the disconnected player.
    for invitation_id, invitation in list(invitations.items()):
        if my_id in (invitation["from"], invitation["to"]):
            other_id = (
                invitation["to"] if invitation["from"] == my_id
                else invitation["from"]
            )
            other_sid = users.get(other_id)

            if other_sid:
                socketio.emit("friend_offline", {"user_id": my_id}, to=other_sid)

            invitations.pop(invitation_id, None)

    # Notify the other player if a multiplayer game is interrupted.
    for room, game in list(games.items()):
        if my_id in game["players"]:
            for player_id in game["players"]:
                if player_id != my_id:
                    player_sid = users.get(player_id)
                    if player_sid:
                        socketio.emit(
                            "opponent_disconnected",
                            {"user_id": my_id},
                            to=player_sid
                        )
            games.pop(room, None)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    socketio.run(app, host="0.0.0.0", port=port)
