// Runs a project's own dev server in the sandbox: the same walls as the chat's shell, plus the ports it was given and
// nothing else. No internet, no other port of this Mac, and nobody else on the network can reach it.
// Started by server.py with its settings as one JSON argument; ends with the server, or when LumaCode goes away.
import { spawn } from "node:child_process";
import { pathToFileURL } from "node:url";

const { sdk, command, cwd, ports, filesystem } = JSON.parse(process.argv[2]);
const { SandboxManager } = await import(pathToFileURL(sdk).href);
await SandboxManager.initialize({ network: { allowedDomains: [], deniedDomains: [], allowLocalBinding: true }, filesystem });

// srt opens every local port at once. Swap its three rules for ones that name ours, and refuse to run if they moved.
const each = (f) => ports.map(f).join("\n");
const swaps = [
  ['(allow network-bind (local ip "*:*"))', each((p) => `(allow network-bind (local ip "*:${p}"))`)],
  ['(allow network-inbound (local ip "*:*"))',
    each((p) => `(allow network-inbound (local ip "localhost:${p}"))`)],
  ['(allow network-outbound (remote ip "localhost:*"))', each((p) => `(allow network-outbound (remote ip "localhost:${p}"))`)],
];
const { argv, env } = await SandboxManager.wrapWithSandboxArgv(command);
for (const [wide, narrow] of swaps) {
  const i = argv.findIndex((a) => a.includes(wide));
  if (i < 0) { console.error("LumaCode: the sandbox's rules have changed, so the server wasn't started"); process.exit(97); }
  argv[i] = argv[i].split(wide).join(narrow);
}

const child = spawn(argv[0], argv.slice(1), { cwd, env: { ...process.env, ...env }, stdio: ["ignore", "inherit", "inherit"] });
const stop = () => { try { process.kill(-process.pid, "SIGKILL"); } catch { process.exit(1); } };  // our own group, ourselves included
process.stdin.on("end", stop).on("error", stop).resume();  // LumaCode holds the other end
process.on("SIGTERM", stop);
child.on("error", (e) => { console.error(String(e)); process.exit(1); });
child.on("exit", (code) => process.exit(code ?? 1));
