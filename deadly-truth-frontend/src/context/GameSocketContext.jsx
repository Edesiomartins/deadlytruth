import { createContext, useContext, useEffect, useMemo, useSyncExternalStore } from "react";
import { useMatch } from "react-router-dom";
import { useAuth } from "./AuthContext";
import { createGameSocketSession } from "./gameSocketSession";

const GameSocketContext = createContext(null);
const LOBBY_ROOM_ID = "sala-geral";
const WS_URL = (import.meta.env.VITE_API_URL || "https://deadlytruth-backend-production.up.railway.app")
  .replace(/^http/, "ws")
  .replace(/\/+$/, "");

export function GameSocketProvider({ children }) {
  const { isAuthenticated, token, user } = useAuth();
  const gameRoom = useMatch("/game/:roomId")?.params.roomId;
  const lobby = useMatch("/lobby");
  const home = useMatch("/");
  const roomId = gameRoom || (lobby || home ? LOBBY_ROOM_ID : null);
  // O servidor associa o apelido à conexão no handshake. Reabra somente se
  // a identidade mudar, não quando a mesma sala troca de tela.
  const identity = isAuthenticated && user ? user.nickname || user.email : null;
  const session = useMemo(() => createGameSocketSession({
    openSocket: () => new WebSocket(`${WS_URL}/ws/${encodeURIComponent(roomId)}?token=${encodeURIComponent(token)}`),
  }), [roomId, token]);
  const status = useSyncExternalStore(session.subscribeStatus, session.getStatus);

  useEffect(() => {
    if (!roomId || !token || !identity) return;
    session.start();
    return () => session.stop();
  }, [session, roomId, token, identity]);

  return (
    <GameSocketContext.Provider value={{
      roomId,
      status,
      connected: status === "open",
      send: session.send,
      subscribe: session.subscribe,
    }}>
      {children}
    </GameSocketContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useGameSocket() {
  return useContext(GameSocketContext);
}
