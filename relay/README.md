# Your own relay

You do not need this to use the app: the bridge uses the relay of this project by default. With your own you depend on nobody else's account and quota.

The phone and the bridge on your computer meet at this small program in your Cloudflare account. Neither needs a public address. It only passes messages on. They are encrypted between phone and computer, and the relay has no key. It stores nothing.

You need Node.js 22 or newer and a Cloudflare account; the free Workers plan is enough. In this folder:

    npm install
    npx wrangler login      # opens the browser
    npx wrangler deploy

The first time, Wrangler asks for the name of your `workers.dev` address. At the end it prints the address of the relay:

    https://room-relay.your-name.workers.dev

Opened in a browser, it says "Room Viewer relay is running." A new address can need some minutes.

Give it to the bridge once, it is remembered:

    bridge/start_bridge.command --relay https://room-relay.your-name.workers.dev

A page with a QR code opens. Scan it with the app, also if the phone was paired before. After that end this window with `q` and go on in the background: `bridge/service.sh start`. The phone gets the new address from it. `--relay default` goes back to the relay of this project.

After changes in this folder run `npx wrangler deploy` again. `npx wrangler delete` removes the relay.

## Who can use it

Only a phone that has the channel from your QR code can join, and only while your bridge is connected. Nobody can take the place of your computer. Someone who guesses the address of the relay could run their own channel on it and use up your daily quota. To prevent that, set an access key of your choice and give the same one to the bridge:

    npx wrangler secret put RELAY_KEY
    bridge/start_bridge.command --relay-key <the same key>

## Limits of the free plan

100,000 requests a day, reset at midnight UTC; 20 messages count as one request. Waiting costs nothing. A room that is open for an hour uses about 250, and 100 MB of photos, videos or models about 80. When the quota is used up, the phone shows the computer as unavailable until the next day. Then use Tailscale or a paid plan.

## When something goes wrong

`npx wrangler tail` shows live who connects, disconnects and is refused, with a short name for each channel, never with content or keys. The other two sides: `data/bridge.log`, lines `RELAY`, and the log of the app, lines `relay`.

Test on this computer, without an account: `python3 bridge/tests/test_relay.py`.
