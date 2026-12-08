@socketio.on("connect_friend")
def connect_friend(data):
    my_id = current_user()
    friend_id = str((data or {}).get("friend_id", "")).upper().strip()

    if not my_id:
        emit("friend_not_found", {
            "message": "Your connection is still loading. Please try again."
        })
        return

    if not friend_id or friend_id == my_id:
        emit("friend_not_found", {
            "message": "Enter a valid friend's Special User ID."
        })
        return

    with db() as con:
        row = con.execute(
            "SELECT user_id FROM players WHERE user_id=?",
            (friend_id,)
        ).fetchone()

    if not row:
        emit("friend_not_found", {
            "message": "This Special User ID is not registered."
        })
        return

    friend_sid = users.get(friend_id)

    if not friend_sid:
        emit("friend_not_found", {
            "message": "Player is registered but currently offline. Ask them to open Gamers Arena."
        })
        return

    emit("friend_found", {"friend_id": friend_id})
