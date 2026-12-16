const RETRY_DELAYS = [1000, 2000, 4000, 8000, 15000];
const STABLE_CONNECTION_MS = 30000;
const MAX_PENDING_EVENTS = 256;

export function createGameSocketSession({
  openSocket,
  schedule = setTimeout,
  cancel = clearTimeout,
}) {
  let running = false;
  let socket = null;
  let timer = null;
  let attempts = 0;
  let status = "offline";
  let hello = null;
  let roster = null;
  let pending = [];
  const views = { lobby: new Set(), game: new Set() };
  const statusListeners = new Set();

  function setStatus(next) {
    if (status === next) return;
    status = next;
    statusListeners.forEach((listener) => listener());
  }

  function queueConnection(delay) {
    timer = schedule(() => {
      timer = null;
      if (!running) return;
      let connection;
      try {
        connection = openSocket();
      } catch {
        retry();
        return;
      }
      socket = connection;
      let openedAt = null;
      connection.onopen = () => {
        if (socket !== connection) return;
        openedAt = Date.now();
        setStatus("open");
      };
      connection.onclose = ({ code }) => {
        if (socket !== connection) return;
        socket = null;
        if (openedAt !== null && Date.now() - openedAt >= STABLE_CONNECTION_MS) attempts = 0;
        if (code === 1000 || code === 1008) setStatus("offline");
        else retry();
      };
      connection.onmessage = ({ data }) => {
        if (socket !== connection) return;
        let event;
        try {
          event = JSON.parse(data);
        } catch {
          return;
        }
        if (typeof event?.type !== "string") return;
        if (event.type === "hello") {
          hello = event;
          roster = null;
        } else if (event.type === "players_update" && Array.isArray(event.players)) {
          roster = { type: event.type, players: event.players };
        }
        if (!views.game.size) {
          pending.push(event);
          if (pending.length > MAX_PENDING_EVENTS) pending.shift();
        }
        views.game.forEach((handler) => handler(event));
        views.lobby.forEach((handler) => handler(event));
      };
    }, delay);
  }

  function retry() {
    if (!running || attempts >= RETRY_DELAYS.length) {
      setStatus("offline");
      return;
    }
    setStatus("reconnecting");
    queueConnection(RETRY_DELAYS[attempts++]);
  }

  return {
    start() {
      if (running) return;
      running = true;
      attempts = 0;
      setStatus("connecting");
      queueConnection(0);
    },
    stop() {
      running = false;
      if (timer !== null) cancel(timer);
      timer = null;
      const previous = socket;
      socket = null;
      previous?.close();
      hello = roster = null;
      pending = [];
      setStatus("offline");
    },
    subscribe(view, handler) {
      views[view].add(handler);
      if (view === "game") {
        const buffered = pending;
        pending = [];
        // Não reaplique o hello antigo em uma reinscrição sem eventos novos
        // (por exemplo, o ciclo extra de efeitos do React StrictMode).
        if (buffered.length && hello && !buffered.includes(hello)) handler(hello);
        for (const event of buffered) handler(event);
      } else if (roster || hello) {
        handler(roster || hello);
      }
      return () => views[view].delete(handler);
    },
    subscribeStatus(listener) {
      statusListeners.add(listener);
      return () => statusListeners.delete(listener);
    },
    getStatus: () => status,
    send(message) {
      if (socket?.readyState !== 1) return false;
      try {
        socket.send(JSON.stringify(message));
        return true;
      } catch {
        return false;
      }
    },
  };
}
