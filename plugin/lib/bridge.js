import { spawn } from 'node:child_process';

/**
 * Error carrying a stable machine code. The registry only preserves `code` for
 * HarnessError subclasses, so the message repeats it for the model.
 */
export class BridgeError extends Error {
  constructor(code, message, detail) {
    super(`${code}: ${message}`);
    this.name = 'BridgeError';
    this.code = code;
    this.detail = detail;
  }
}

function abortError() {
  const error = new Error('ingest aborted');
  error.name = 'AbortError';
  return error;
}

/**
 * Run the Python bridge once and parse its JSON reply.
 *
 * @param {object} options
 * @param {string} options.python absolute interpreter path
 * @param {string} options.script absolute path of omnilector_bridge.py
 * @param {object} options.payload request object serialized to stdin
 * @param {AbortSignal} [options.signal] caller cancellation
 * @param {number} [options.timeoutMs] hard deadline for the child process
 * @param {(chunk: string) => void} [options.onStderr] streaming diagnostics
 * @returns {Promise<object>} the bridge reply
 */
export function runBridge({ python, script, payload, signal, timeoutMs = 600000, onStderr }) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError());
      return;
    }

    const child = spawn(python, ['-X', 'utf8', script], {
      windowsHide: true,
      stdio: ['pipe', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
    });

    let stdout = '';
    let stderr = '';
    let settled = false;
    let timer = null;

    const cleanup = () => {
      if (timer) clearTimeout(timer);
      signal?.removeEventListener('abort', onAbort);
    };
    const settle = (fn, value) => {
      if (settled) return;
      settled = true;
      cleanup();
      fn(value);
    };
    const onAbort = () => {
      child.kill();
      settle(reject, abortError());
    };

    signal?.addEventListener('abort', onAbort, { once: true });

    timer = setTimeout(() => {
      child.kill();
      settle(reject, new BridgeError('TIMEOUT', `omnilector did not finish within ${Math.round(timeoutMs / 1000)}s`));
    }, timeoutMs);

    child.stdout.setEncoding('utf8');
    child.stderr.setEncoding('utf8');
    child.stdout.on('data', (chunk) => {
      stdout += chunk;
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk;
      if (stderr.length > 20000) stderr = stderr.slice(-20000);
      onStderr?.(chunk);
    });

    child.on('error', (error) => {
      settle(reject, new BridgeError('PYTHON_UNAVAILABLE', `${python} could not be started (${error.message})`));
    });

    child.on('close', (code) => {
      const text = stdout.trim();
      if (!text) {
        settle(reject, new BridgeError('NO_OUTPUT', `bridge exited with code ${code}: ${stderr.trim().slice(-600) || 'no output'}`));
        return;
      }
      let reply;
      try {
        reply = JSON.parse(text);
      } catch {
        settle(reject, new BridgeError('BAD_OUTPUT', `bridge printed non-JSON: ${text.slice(0, 300)}`));
        return;
      }
      if (!reply.ok) {
        const issue = reply.error ?? {};
        settle(reject, new BridgeError(issue.code ?? 'BRIDGE_FAILED', issue.message ?? 'unknown bridge failure', stderr.trim().slice(-600)));
        return;
      }
      settle(resolve, reply);
    });

    child.stdin.on('error', () => {
      /* the child may exit before the request is fully written */
    });
    child.stdin.end(JSON.stringify(payload), 'utf8');
  });
}
