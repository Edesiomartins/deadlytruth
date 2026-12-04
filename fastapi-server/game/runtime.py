"""Estado em memória compartilhado pelas salas. Um único dicionário por conceito."""

ROOMS = {}  # {room_id: {"case": {...}, "chat": [...], "players": [...], "game_active": bool}}
CONNECTIONS = {}  # {room_id: [WebSocket, ...]}
CONNECTION_PLAYERS = {}  # {room_id: {id(websocket): {"id": str, "name": str}}}
GAME_TASKS = {}  # {room_id: asyncio.Task}
VALID_PHASES = {
    "lobby",
    "intro",
    "investigation",
    "turn",
    "interrogation",
    "defense",
    "voting",
    "resolution",
    "ended",
}
_turn_locks: dict = {}
