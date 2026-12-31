// Room Viewer relay: passes encrypted messages between one phone and the computer it is paired with.
//
// It stores nothing and never sees content: what passes is encrypted between the phone and the computer (bridge/secure_channel.py).
// A channel is 32 hex digits, the beginning of the SHA-256 of a secret that only the computer has. So nobody can take the
// place of the computer, and nobody can find a channel without its QR code. No list of channels is needed for that.
//
//   GET /v1/host    X-RV-Token: the secret (64 hex digits)     the computer, one per channel, a newer one replaces it
//   GET /v1/phone   X-RV-Token: the channel (32 hex digits)    the phone, one per channel, only while the computer is there
//
// Messages of the phone go to the computer unchanged. Those of the computer start with the 4-byte number of the
// connection they are meant for. As text the computer gets {"open": number} and {"closed": number}, and may send {"close": number}.
import { DurableObject } from 'cloudflare:workers';

const MAX_MESSAGE = 66000;                  // a Noise message has at most 65535 bytes
const MAX_MESSAGES = 3000, WINDOW = 10000;  // per connection and 10 seconds
const MAX_JOINS = 30;                       // phone connections per channel and minute
const REPLACED = 4001, OFFLINE = 4002, REFUSED = 4003, TOO_MUCH = 4004;

const hex = (buffer) => [...new Uint8Array(buffer)].map((b) => b.toString(16).padStart(2, '0')).join('');
const sha256 = (text) => crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
const refuse = (status, error) => Response.json({ error }, { status });

export default {
  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (path === '/') return new Response('Room Viewer relay is running.\n');
    const role = { '/v1/host': 'host', '/v1/phone': 'phone' }[path];
    if (!role || request.method !== 'GET') return refuse(404, 'not_found');
    if (request.headers.get('Upgrade')?.toLowerCase() !== 'websocket' || request.headers.has('Origin')) return refuse(400, 'bad_request');    // no web pages
    const token = request.headers.get('X-RV-Token') ?? '';
    if (!(role === 'host' ? /^[0-9a-f]{64}$/ : /^[0-9a-f]{32}$/).test(token)) return refuse(400, 'bad_request');
    if (env.CONNECTIONS && !(await env.CONNECTIONS.limit({ key: request.headers.get('CF-Connecting-IP') ?? '-' })).success) {
      console.warn(`refused ${role}: too many connections from one address`);
      return refuse(429, 'too_fast');
    }
    if (role === 'host' && env.RELAY_KEY) {
      const [a, b] = await Promise.all([sha256(env.RELAY_KEY), sha256(request.headers.get('X-RV-Relay-Key') ?? '')]);
      if (!crypto.subtle.timingSafeEqual(a, b)) {
        console.warn('refused host: wrong RELAY_KEY');
        return refuse(403, 'wrong_relay_key');
      }
    }
    const channel = role === 'host' ? hex(await sha256(token)).slice(0, 32) : token;
    // The channel is a secret, so the log gets a name that cannot be used to join it.
    const headers = { Upgrade: 'websocket', 'X-Role': role, 'X-Name': hex(await sha256('log ' + channel)).slice(0, 8) };
    return env.CHANNELS.get(env.CHANNELS.idFromName(channel)).fetch('https://channel/', { headers });
  },
};

export class Channel extends DurableObject {
  joins = [];
  counts = new WeakMap();

  // With acceptWebSocket the object can be evicted while the connections stay open, so everything about a connection is in its attachment.
  sockets(role) {
    return this.ctx.getWebSockets(role).filter((ws) => !ws.deserializeAttachment().gone);
  }

  drop(ws, code, reason) {
    const a = ws.deserializeAttachment();
    if (a.gone) return;
    ws.serializeAttachment({ ...a, gone: true });
    try {
      ws.close(code, reason);
    } catch {
      // closed already
    }
    console.log(`${a.name} ${a.role} closed: ${code} ${reason}`);
  }

  async fetch(request) {
    const role = request.headers.get('X-Role'), name = request.headers.get('X-Name');
    const [host] = this.sockets('host');
    if (role === 'phone') {
      const now = Date.now();
      this.joins = this.joins.filter((t) => now - t < 60000);
      if (!host || this.joins.length >= MAX_JOINS) {
        console.log(`${name} phone refused: ${host ? 'too many connections' : 'the computer is not connected'}`);
        return host ? refuse(429, 'too_fast') : refuse(404, 'computer_offline');
      }
      this.joins.push(now);
    }
    for (const ws of this.sockets(role)) this.drop(ws, REPLACED, 'replaced');
    if (role === 'host') this.dropPhones();       // their encrypted session was with the earlier connection
    const { 0: client, 1: server } = new WebSocketPair();
    const number = crypto.getRandomValues(new Uint32Array(1))[0];
    this.ctx.acceptWebSocket(server, [role]);
    server.serializeAttachment({ role, name, number, gone: false });
    if (role === 'phone') this.send(host, JSON.stringify({ open: number }));
    console.log(`${name} ${role} connected`);
    return new Response(null, { status: 101, webSocket: client });
  }

  dropPhones() {
    for (const ws of this.sockets('phone')) this.drop(ws, OFFLINE, 'computer offline');
  }

  send(ws, data) {
    try {
      ws.send(data);
    } catch (e) {
      console.warn(`${ws.deserializeAttachment().name} sending failed: ${e.message}`);
    }
  }

  tooMuch(ws, size) {
    const now = Date.now(), c = this.counts.get(ws);
    if (!c || now - c.since > WINDOW) this.counts.set(ws, { since: now, n: 1 });
    else c.n += 1;
    return size > MAX_MESSAGE || (c && c.n > MAX_MESSAGES);
  }

  webSocketMessage(ws, message) {
    const a = ws.deserializeAttachment(), text = typeof message === 'string';
    if (a.gone) return;
    if (this.tooMuch(ws, text ? message.length : message.byteLength)) return this.leave(ws, TOO_MUCH, 'too much');
    if (a.role === 'phone') {
      const [host] = this.sockets('host');
      if (text || !host) return this.leave(ws, text ? REFUSED : OFFLINE, text ? 'text is not allowed' : 'computer offline');
      return this.send(host, message);
    }
    let number, close = false;
    if (text) {
      try {
        number = JSON.parse(message).close;
        close = true;
      } catch {
        return;
      }
    } else if (message.byteLength > 4) number = new DataView(message).getUint32(0);
    const phone = this.sockets('phone').find((p) => p.deserializeAttachment().number === number);
    if (!phone) return;                   // it has left meanwhile
    if (close) this.drop(phone, REFUSED, 'refused by the computer');
    else this.send(phone, message.slice(4));
  }

  /** The connection is over: the other side has to know. */
  leave(ws, code, reason) {
    const a = ws.deserializeAttachment();
    if (a.gone) return;                   // it was replaced or dropped, that is settled already
    this.drop(ws, code, reason);
    if (a.role === 'host') return this.dropPhones();
    for (const host of this.sockets('host')) this.send(host, JSON.stringify({ closed: a.number }));
  }

  webSocketClose(ws, code, reason) {
    this.leave(ws, 1000, `by the other side, ${code}`);
  }

  webSocketError(ws, error) {
    this.leave(ws, REFUSED, 'connection error');
  }
}
