'use strict';

const http = require('node:http');
const { spawn } = require('node:child_process');
const { readFileSync } = require('node:fs');
const { createInterface } = require('node:readline');

const page = readFileSync(__dirname + '/index.html');
const worker = spawn('python', ['-u', 'expenses.py'], {
  cwd: __dirname, stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true
});

function json(res, status, body) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(body));
}

// The worker sends exactly one reply per line, in input order.
const pending = [];
function request(res, operation, value) {
  pending.push(res);
  worker.stdin.write(JSON.stringify([operation, value]) + '\n');
}

const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'http://127.0.0.1');
    if (req.method === 'GET' && url.pathname === '/') {
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end(page);
    } else if (req.method === 'GET' && url.pathname === '/api/summary') {
      const months = url.searchParams.getAll('month');
      request(res, 'summary', months.length === 1 ? months[0] : null);
    } else if (req.method === 'POST' && url.pathname === '/api/expenses') {
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      const body = new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks));
      request(res, 'add', JSON.parse(body));
    } else {
      json(res, 404, { error: 'Not found' });
    }
  } catch {
    json(res, 400, { error: 'Invalid request or JSON body' });
  }
});

let stopping = false;
function stop(error) {
  if (stopping) return;
  stopping = true;
  if (error) {
    console.error(error);
    process.exitCode = 1;
  }
  process.stdin.pause();
  server.close();
  server.closeAllConnections();
  worker.stdin.end();
}

const lines = createInterface({ input: worker.stdout });
lines.once('line', ready => {
  if (stopping) return;
  if (ready !== 'ready') return stop('Worker failed to initialize');
  lines.on('line', line => {
    const [status, body] = JSON.parse(line);
    json(pending.shift(), status, body);
  });
  server.listen(Number(process.env.PORT ?? 3000), '127.0.0.1', () => {
    console.log('http://127.0.0.1:' + server.address().port + '/');
  });
});
worker.on('error', stop);
worker.stdin.on('error', stop);
worker.on('exit', () => stop('Expense worker exited unexpectedly'));
server.on('error', stop);
process.on('SIGINT', () => stop());
process.on('SIGTERM', () => stop());
process.stdin.on('end', () => stop());
process.stdin.resume();
