import assert from "node:assert/strict";
import { test } from "node:test";
import { createGameSocketSession } from "../src/context/gameSocketSession.js";

function setup() {
  const sockets = [];
  const timers = new Map();
  const session = createGameSocketSession({
    openSocket() {
      const socket = {
        readyState: 0,
        closed: 0,
        sent: [],
        send(data) { this.sent.push(JSON.parse(data)); },
        close() { this.closed += 1; },
        receive(type) { this.onmessage({ data: JSON.stringify({ type }) }); },
      };
      sockets.push(socket);
      return socket;
    },
    schedule(callback, delay) {
      const id = Symbol();
      timers.set(id, { callback, delay });
      return id;
    },
    cancel(id) { timers.delete(id); },
  });
  function runTimer() {
    const [id, { callback, delay }] = timers.entries().next().value;
    timers.delete(id);
    callback();
    return delay;
  }
  session.start();
  assert.equal(runTimer(), 0);
  return { session, sockets, timers, runTimer };
}

test("mantém o socket e entrega em ordem os eventos entre Lobby e Game", () => {
  const { session, sockets } = setup();
  const [socket] = sockets;
  socket.readyState = 1;
  socket.onopen();
  const lobby = [];
  const unsubscribe = session.subscribe("lobby", ({ type }) => lobby.push(type));
  socket.receive("hello");
  socket.receive("you_are_killer");
  socket.receive("pista");
  socket.receive("game_start");
  unsubscribe();
  socket.receive("turn_start");
  const game = [];
  const unsubscribeGame = session.subscribe("game", ({ type }) => game.push(type));
  socket.receive("player_message");
  assert.ok(lobby.includes("game_start"));
  assert.deepEqual(game, ["hello", "you_are_killer", "pista", "game_start", "turn_start", "player_message"]);
  assert.equal(sockets.length, 1);
  assert.equal(socket.closed, 0);
  assert.equal(session.send({ type: "message", text: "Olá" }), true);
  assert.deepEqual(socket.sent, [{ type: "message", text: "Olá" }]);
  unsubscribeGame();
  session.subscribe("game", ({ type }) => game.push(type));
  assert.equal(game.at(-1), "player_message");
  session.stop();
  assert.equal(socket.closed, 1);
});

test("reconecta no mesmo fluxo e entrega hello e snapshot após reabrir", () => {
  const { session, sockets, runTimer } = setup();
  const events = [];
  session.subscribe("game", ({ type }) => events.push(type));
  sockets[0].onclose({ code: 1006 });
  assert.equal(session.send({ type: "message" }), false);
  assert.equal(runTimer(), 1000);
  sockets[1].readyState = 1;
  sockets[1].onopen();
  sockets[1].receive("hello");
  sockets[1].receive("snapshot");
  assert.equal(session.getStatus(), "open");
  assert.deepEqual(events, ["hello", "snapshot"]);
});

test("limita backoff e tentativas e cancela a reconexão ao sair", () => {
  const { session, sockets, timers, runTimer } = setup();
  for (const delay of [1000, 2000, 4000, 8000, 15000]) {
    sockets.at(-1).onclose({ code: 1006 });
    assert.equal(runTimer(), delay);
  }
  sockets.at(-1).onclose({ code: 1006 });
  assert.equal(timers.size, 0);
  assert.equal(session.getStatus(), "offline");
  session.stop();

  const pending = setup();
  pending.sockets[0].onclose({ code: 1006 });
  pending.session.stop();
  assert.equal(pending.timers.size, 0);

  const denied = setup();
  denied.sockets[0].onclose({ code: 1008 });
  assert.equal(denied.timers.size, 0);
});
