// lib/index.js — DSH Host plugin for WinUIA Desktop Control Center.
//
// Provides:
// 1. Local REST API `/api/win-uia/*` on DSH's webServer for the native Web UI panel.
// 2. DSH-exclusive per-workspace desktop control enforcement via `ctx.tools.guard`.

import {
  callControlCli,
  checkDshMcpMounted,
  listDshWorkspaces,
  mountDshMcpConfig,
  resolveCorePaths,
  resolvePolicyForSession,
  writeWorkspacePolicy,
} from './store.js';

export const name = 'dsh-win-uia';
export const inject = ['webServer'];

const API_PREFIX = '/dsh-win-uia/api';

const WIN_WRITE_TOOLS = new Set([
  'win_click',
  'win_type',
  'win_hotkey',
  'win_scroll',
  'win_batch',
  'win_focus_window',
]);

const WIN_READ_TOOLS = new Set([
  'win_list_windows',
  'win_ui_tree',
  'win_ocr_scan',
  'win_screenshot',
]);

function normalizeWinToolName(rawName) {
  const s = String(rawName || '').trim();
  if (!s) return '';
  if (WIN_WRITE_TOOLS.has(s) || WIN_READ_TOOLS.has(s)) return s;
  // MCP tool names in DSH may be namespaced (e.g. mcp__win-uia-mcp__win_click or win-uia-mcp/win_click)
  for (const t of [...WIN_WRITE_TOOLS, ...WIN_READ_TOOLS]) {
    if (s.endsWith(`_${t}`) || s.endsWith(`:${t}`) || s.endsWith(`/${t}`) || s.endsWith(`.${t}`)) {
      return t;
    }
  }
  return '';
}

function isLoopbackRequest(req) {
  const addr = String(req?.socket?.remoteAddress || '');
  if (!addr) return true;
  return (
    addr === '127.0.0.1' ||
    addr === '::1' ||
    addr === '::ffff:127.0.0.1' ||
    addr.startsWith('127.')
  );
}

function writeJson(res, status, data) {
  const body = JSON.stringify(data);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  });
  res.end(body);
}

async function readJsonBody(req) {
  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    total += chunk.length;
    if (total > 512 * 1024) throw new Error('Request body too large');
    chunks.push(chunk);
  }
  const text = Buffer.concat(chunks).toString('utf8').trim();
  return text ? JSON.parse(text) : {};
}

async function buildCombinedState() {
  const corePaths = resolveCorePaths();
  const mcpCheck = checkDshMcpMounted();
  const wsData = listDshWorkspaces();
  const cliRes = await callControlCli('dashboard', {}, 12000);

  return {
    ok: true,
    coreInstalled: corePaths.installed,
    coreDir: corePaths.coreDir,
    dshMcpMounted: mcpCheck.mounted,
    dshPatchPath: mcpCheck.path,
    dashboard: cliRes.ok ? cliRes.data : null,
    coreError: cliRes.ok ? null : cliRes.error || 'core_unavailable',
    workspaces: wsData,
  };
}

export function apply(ctx) {
  // 1. DSH-Exclusive: Per-workspace desktop control policy enforcer
  ctx.inject(['tools'], (scoped) => {
    if (typeof scoped.tools?.guard !== 'function') return;
    scoped.tools.guard((exec) => {
      const winTool = normalizeWinToolName(exec?.name);
      if (!winTool) return undefined;

      const sessionId =
        exec?.session?.id ||
        exec?.agent?.session?.id ||
        exec?.sessionId ||
        ctx.get?.('agents')?.currentInitiator?.()?.session?.id ||
        '';
      const cwd =
        exec?.cwd ||
        exec?.session?.cwd ||
        exec?.agent?.session?.cwd ||
        '';

      const { workspaceTitle, policy } = resolvePolicyForSession({ sessionId, cwd });
      if (policy === 'disabled') {
        return `[dsh-win-uia] 工作区「${workspaceTitle}」已禁用 Windows 桌面操控。如需使用，请在左侧「桌面操控」面板中调整该工作区权限。`;
      }
      if (policy === 'readonly' && WIN_WRITE_TOOLS.has(winTool)) {
        return `[dsh-win-uia] 工作区「${workspaceTitle}」当前为「仅只读感知」模式，已拦截写入动作 ${winTool}（允许 win_list_windows / win_ui_tree / win_ocr_scan）。`;
      }
      return undefined;
    });
  });

  // 2. Host HTTP API for the DSH Web UI Control Panel
  ctx.effect(
    () =>
      ctx.webServer.register({
        kind: 'prefix',
        path: API_PREFIX,
        handler: async (req, res) => {
          if (!isLoopbackRequest(req)) {
            writeJson(res, 403, { ok: false, error: 'Loopback access only' });
            return;
          }

          const url = new URL(req.url || '/', 'http://dsh.internal');
          const sub = url.pathname.replace(/^\/dsh-win-uia\/api\/?/, '');

          try {
            if (req.method === 'GET' && (sub === '' || sub === 'state')) {
              writeJson(res, 200, await buildCombinedState());
              return;
            }

            if (req.method === 'GET' && sub === 'running-apps') {
              const r = await callControlCli('list-running-apps', {}, 10000);
              writeJson(res, 200, r);
              return;
            }

            if (req.method === 'POST' && sub === 'diagnose') {
              const diag = await callControlCli('diagnose', {}, 15000);
              const mcpCheck = checkDshMcpMounted();
              const corePaths = resolveCorePaths();
              const checks = Array.isArray(diag?.data?.checks) ? [...diag.data.checks] : [];
              if (!corePaths.installed) {
                checks.unshift({
                  id: 'core_venv',
                  label: 'win-uia-mcp 核心环境',
                  ok: false,
                  detail: '未检测到 .venv/Scripts/python.exe',
                });
              }
              checks.push({
                id: 'dsh_mcp',
                label: 'DSH MCP 挂载 (cordis.patch.yml)',
                ok: mcpCheck.mounted,
                detail: mcpCheck.mounted
                  ? `已挂载 win-uia-mcp (${mcpCheck.path})`
                  : `尚未在 ${mcpCheck.path} 中配置 mcp-manager`,
              });
              writeJson(res, 200, {
                ok: true,
                allOk: checks.every((c) => c.ok),
                checks,
                coreDir: corePaths.coreDir,
              });
              return;
            }

            if (req.method === 'POST') {
              const body = await readJsonBody(req);

              if (sub === 'workspace-policy') {
                writeWorkspacePolicy(body.workspaceId, body.policy);
                writeJson(res, 200, await buildCombinedState());
                return;
              }

              if (sub === 'mount-mcp') {
                const resMount = mountDshMcpConfig();
                const combined = await buildCombinedState();
                combined.mountResult = resMount;
                writeJson(res, 200, combined);
                return;
              }

              const map = {
                killswitch: 'set-killswitch',
                approval: 'set-approval',
                'preview-approval': 'preview-approval',
                harness: 'set-harness',
                'add-harness': 'add-harness',
                'remove-harness': 'remove-harness',
                settings: 'update-settings',
              };
              const cliCmd = map[sub];
              if (cliCmd) {
                const timeout = cliCmd === 'preview-approval' ? 25000 : 12000;
                const r = await callControlCli(cliCmd, body, timeout);
                if (!r.ok) {
                  writeJson(res, 400, r);
                  return;
                }
                const combined = await buildCombinedState();
                if (r.data?.preview_decision) {
                  combined.previewDecision = r.data.preview_decision;
                }
                writeJson(res, 200, combined);
                return;
              }
            }

            writeJson(res, 404, { ok: false, error: `Unknown endpoint: ${sub}` });
          } catch (err) {
            writeJson(res, 500, {
              ok: false,
              error: err instanceof Error ? err.message : String(err),
            });
          }
        },
      }),
    'dsh-win-uia: webServer routes'
  );
}
