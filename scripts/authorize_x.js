// Authorize the X app in .env to post as @oecs_bot, when another account owns the app.
// Prints a link to approve while logged in as @oecs_bot, asks for the PIN X shows,
// and replaces the access token and secret in .env. Never prints the tokens.
//
//   node scripts/authorize_x.js
const fs = require('fs');
const path = require('path');
const readline = require('readline/promises');
const { TwitterApi } = require('twitter-api-v2');

const ENV = path.join(__dirname, '..', '.env');
require('dotenv').config({ path: ENV });
const ACCOUNT = 'oecs_bot';

async function main() {
  const app = { appKey: process.env.TWITTER_API_KEY, appSecret: process.env.TWITTER_API_KEY_SECRET };
  const link = await new TwitterApi(app).generateAuthLink('oob');
  console.log(`\n1. In a browser logged in to X as @${ACCOUNT}, open:\n\n   ${link.url}\n\n2. Approve, then copy the PIN.\n`);
  if (process.argv.includes('--check')) return;

  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  const pin = (await rl.question('PIN: ')).trim();
  rl.close();
  const res = await new TwitterApi({
    ...app, accessToken: link.oauth_token, accessSecret: link.oauth_token_secret,
  }).login(pin);
  if (res.screenName.toLowerCase() !== ACCOUNT) {
    throw new Error(`Approved by @${res.screenName}, not @${ACCOUNT}. .env not changed.`);
  }

  let env = fs.readFileSync(ENV, 'utf8');
  for (const [key, value] of [['TWITTER_ACCESS_TOKEN', res.accessToken], ['TWITTER_ACCESS_TOKEN_SECRET', res.accessSecret]]) {
    const line = new RegExp(`^\\s*${key}\\s*=.*$`, 'm');
    if (!line.test(env)) throw new Error(`${key} not found in .env. .env not changed.`);
    env = env.replace(line, () => `${key}=${value}`);
  }
  fs.writeFileSync(ENV, env);
  console.log(`Saved: the bot now posts as @${res.screenName}.`);
}

main().catch((e) => {
  console.error(e.message, e.data ? JSON.stringify(e.data) : '');
  process.exit(1);
});
