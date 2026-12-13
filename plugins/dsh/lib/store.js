// lib/store.js — Zero-dependency bridge between DSH host, win-uia-mcp core, and DSH workspace policies.

import { execFile } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const CREATE_NO_WINDOW = 0x08000000;

export function resolveDshHome() {
  const envHome = process.env.DSH_HOME;
  if (envHome && envHome.trim()) return path.resolve(envHome.trim());
  return path.join(os.homedir(), '.dsh');
}

export function resolveCorePaths() {
  const candidates = [];
  if (process.env.WIN_UIA_MCP_DIR) {
    candidates.push(path.resolve(process.env.WIN_UIA_MCP_DIR));
  }
  // User-saved core path (if configured via panel setup)
  const saved = readWorkspacePolicies();
  if (saved.coreDir) {
    candidates.push(path.resolve(saved.coreDir));
  }
  // Monorepo sibling (resolve junction realpath so DSH node_modules link finds core root)
  let realDir = __dirname;
  try {
    realDir = fs.realpathSync(__dirname);
  } catch {
    // ignore
  }
  candidates.push(path.resolve(realDir, '..', '..', '..'));

  // Standard marketplace user install directories
  candidates.push(path.join(resolveDshHome(), 'tools', 'win-uia-mcp'));
  candidates.push(path.join(os.homedir(), '.win-uia-mcp'));

  // Try parsing home cordis.patch.yml for win-uia-mcp cwd/command
  const homePatch = path.join(resolveDshHome(), 'cordis.patch.yml');
  try {
    if (fs.existsSync(homePatch)) {
      const text = fs.readFileSync(homePatch, 'utf8');
      const cwdMatch = text.match(/win-uia-mcp[\s\S]*?cwd:\s*['"]?([^\r\n'"]+)/i);
      if (cwdMatch && cwdMatch[1]) candidates.push(path.resolve(cwdMatch[1].trim()));
    }
  } catch {
    // ignore
  }

  for (const dir of candidates) {
    const py = path.join(dir, '.venv', 'Scripts', 'python.exe');
    const cfg = path.join(dir, 'config.yaml');
    if (fs.existsSync(py)) {
      return {
        installed: true,
        coreDir: dir,
        pythonBin: py,
        configPath: process.env.WIN_UIA_MCP_CONFIG || cfg,
      };
    }
  }

  return {
    installed: false,
    coreDir: path.join(os.homedir(), '.win-uia-mcp'),
    pythonBin: '',
    configPath: process.env.WIN_UIA_MCP_CONFIG || '',
  };
}

export function mountDshMcpConfig() {
  const paths = resolveCorePaths();
  if (!paths.installed) {
    throw new Error('未检测到已安装的 win-uia-mcp Python 环境，请先完成核心安装。');
  }
  const check = checkDshMcpMounted();
  if (check.mounted) {
    return { alreadyMounted: true, path: check.path };
  }
  const homePatch = check.path;
  fs.mkdirSync(path.dirname(homePatch), { recursive: true });
  const existing = fs.existsSync(homePatch) ? fs.readFileSync(homePatch, 'utf8') : '';
  if (existing.trim()) {
    fs.writeFileSync(`${homePatch}.bak-${Date.now()}`, existing, 'utf8');
  }
  const esc = (s) => String(s).replace(/'/g, "''");
  const block = [
    '',
    '# ── WinUIA Desktop Control MCP (mounted by dsh-win-uia) ─────────────────────',
    '- id: mcp-manager',
    "  name: '@deepseek-ai/dsh-mcp-manager'",
    '  config:',
    '    servers:',
    '      win-uia-mcp:',
    '        enabled: true',
    '        transport: stdio',
    `        command: '${esc(paths.pythonBin)}'`,
    '        args:',
    "          - '-m'",
    "          - 'win_uia_mcp'",
    "          - '--transport'",
    "          - 'stdio'",
    `        cwd: '${esc(paths.coreDir)}'`,
    '        env:',
    "          PYTHONUTF8: '1'",
    `          WIN_UIA_MCP_CONFIG: '${esc(paths.configPath)}'`,
    '        startupTimeoutMs: 30000',
    '        toolCallTimeoutMs: 60000',
    '',
  ].join('\n');
  const nextContent = existing.trimEnd() + '\n' + block;
  fs.writeFileSync(homePatch, nextContent, 'utf8');
  return { alreadyMounted: false, path: homePatch };
}

export function checkDshMcpMounted() {
  const homePatch = path.join(resolveDshHome(), 'cordis.patch.yml');
  try {
    if (!fs.existsSync(homePatch)) return { mounted: false, path: homePatch };
    const raw = fs.readFileSync(homePatch, 'utf8');
    const hasMcpManager = raw.includes('dsh-mcp-manager') || raw.includes('mcp-manager');
    const hasWinUia = raw.includes('win-uia-mcp');
    return { mounted: hasMcpManager && hasWinUia, path: homePatch };
  } catch {
    return { mounted: false, path: homePatch };
  }
}

export function callControlCli(cmd, payload = {}, timeoutMs = 15000) {
  const paths = resolveCorePaths();
  if (!paths.installed) {
    return Promise.resolve({
      ok: false,
      coreMissing: true,
      error: '未检测到 win-uia-mcp Python 环境，请先在「体检与向导」中完成核心安装。',
    });
  }

  const body = { ...payload };
  if (paths.configPath) body.config_path = paths.configPath;

  return new Promise((resolve) => {
    const child = execFile(
      paths.pythonBin,
      ['-m', 'win_uia_mcp.control_cli', cmd],
      {
        cwd: paths.coreDir,
        timeout: timeoutMs,
        maxBuffer: 4 * 1024 * 1024,
        windowsHide: true,
        env: {
          ...process.env,
          PYTHONUTF8: '1',
          PYTHONIOENCODING: 'utf-8',
        },
      },
      (err, stdout, stderr) => {
        const out = String(stdout || '').trim();
        for (const line of out.split(/\r?\n/).reverse()) {
          const trimmed = line.trim();
          if (trimmed.startsWith('{') && trimmed.endsWith('}')) {
            try {
              resolve(JSON.parse(trimmed));
              return;
            } catch {
              // continue
            }
          }
        }
        resolve({
          ok: false,
          error: (err && err.message) || String(stderr || '').trim() || 'control_cli failed',
        });
      }
    );
    try {
      child.stdin?.write(JSON.stringify(body));
      child.stdin?.end();
    } catch {
      // ignore
    }
  });
}

// ── DSH-Exclusive Per-Workspace Desktop Control Policy Storage ──────────────

function policyFilePath() {
  return path.join(resolveDshHome(), 'storages', 'win-uia-workspaces.json');
}

export function readWorkspacePolicies() {
  const file = policyFilePath();
  try {
    if (!fs.existsSync(file)) return { defaultPolicy: 'full', policies: {} };
    const parsed = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (parsed && typeof parsed === 'object') {
      return {
        defaultPolicy: ['full', 'readonly', 'disabled'].includes(parsed.defaultPolicy)
          ? parsed.defaultPolicy
          : 'full',
        policies: parsed.policies && typeof parsed.policies === 'object' ? parsed.policies : {},
        coreDir: typeof parsed.coreDir === 'string' ? parsed.coreDir : '',
      };
    }
  } catch {
    // ignore
  }
  return { defaultPolicy: 'full', policies: {} };
}

export function writeWorkspacePolicy(workspaceId, policy) {
  if (!['full', 'readonly', 'disabled'].includes(policy)) {
    throw new Error(`Invalid workspace policy: ${policy}`);
  }
  const current = readWorkspacePolicies();
  if (workspaceId === '__default__') {
    current.defaultPolicy = policy;
  } else {
    current.policies[String(workspaceId)] = policy;
  }
  const file = policyFilePath();
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.tmp.${process.pid}`;
  fs.writeFileSync(tmp, JSON.stringify(current, null, 2), 'utf8');
  fs.renameSync(tmp, file);
  return current;
}

export function listDshWorkspaces() {
  const wsFile = path.join(resolveDshHome(), 'storages', 'workspace.json');
  const policyState = readWorkspacePolicies();
  const list = [];

  try {
    if (fs.existsSync(wsFile)) {
      const raw = JSON.parse(fs.readFileSync(wsFile, 'utf8'));
      const ids = Array.isArray(raw?.global?.workspaceIds) ? raw.global.workspaceIds : [];
      const records = raw?.workspaces || raw?.global?.workspaces || findWorkspacesMap(raw);
      if (records && typeof records === 'object') {
        const orderedIds = ids.length ? ids : Object.keys(records);
        for (const id of orderedIds) {
          const item = records[id];
          if (!item || typeof item !== 'object') continue;
          list.push({
            id,
            title: String(item.title || path.basename(String(item.path || id))),
            path: String(item.path || ''),
            sessionIds: Array.isArray(item.sessionIds) ? item.sessionIds : [],
            policy: policyState.policies[id] || policyState.defaultPolicy,
            hasOverride: Object.prototype.hasOwnProperty.call(policyState.policies, id),
          });
        }
      }
    }
  } catch {
    // ignore
  }

  return {
    defaultPolicy: policyState.defaultPolicy,
    workspaces: list,
  };
}

function findWorkspacesMap(raw) {
  if (!raw || typeof raw !== 'object') return null;
  for (const val of Object.values(raw)) {
    if (!val || typeof val !== 'object') continue;
    if (val.workspaces && typeof val.workspaces === 'object') return val.workspaces;
    const entries = Object.values(val);
    if (entries.length && entries.some((e) => e && typeof e === 'object' && 'sessionIds' in e && 'path' in e)) {
      return val;
    }
  }
  return null;
}

export function resolvePolicyForSession({ sessionId, cwd } = {}) {
  const { defaultPolicy, workspaces } = listDshWorkspaces();
  const normCwd = cwd ? path.resolve(String(cwd)).toLowerCase() : '';

  for (const ws of workspaces) {
    if (sessionId && ws.sessionIds.includes(sessionId)) {
      return { workspaceTitle: ws.title, workspaceId: ws.id, policy: ws.policy };
    }
  }
  if (normCwd) {
    for (const ws of workspaces) {
      if (ws.path && path.resolve(ws.path).toLowerCase() === normCwd) {
        return { workspaceTitle: ws.title, workspaceId: ws.id, policy: ws.policy };
      }
    }
  }
  return { workspaceTitle: '默认工作区', workspaceId: '__default__', policy: defaultPolicy };
}
