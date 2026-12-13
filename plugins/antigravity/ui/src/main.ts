import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

interface HarnessTargetState {
  key: string;
  label: string;
  blocked: boolean;
  currently_blocked: boolean;
  temp_remaining_sec: number;
  processes: string[];
  keywords: string[];
  auto_detected?: boolean;
  is_current_host?: boolean;
}

interface RunningAppItem {
  process_name: string;
  label: string;
  sample_title: string;
  already_guarded: boolean;
}

interface DashboardState {
  server_time: number;
  config_path: string;
  killswitch: {
    tripped: boolean;
    hotkey: string;
    resume_key: string;
  };
  approval?: {
    mode: 'auto' | 'confirm_actions' | 'strict';
    timeout_sec: number;
    snooze_remaining_sec: number;
    allow_key?: string;
    snooze_key?: string;
    deny_key?: string;
    sound_enabled?: boolean;
  };
  self_harness_guard: {
    block_self_harnesses: boolean;
    targets: HarnessTargetState[];
  };
  settings: {
    ocr_enabled: boolean;
    ocr_engine: string;
    frame_diff_enabled: boolean;
    change_threshold_pct: number;
    post_action_delay_ms: number;
    screenshot_quality: number;
  };
  blacklist: {
    processes: string[];
    keywords: string[];
  };
  stats: {
    total_calls: number;
    l1_uia_calls: number;
    l2_ocr_calls: number;
    l3_screenshot_calls: number;
    action_calls: number;
    blocked_calls: number;
    avg_uia_ms: number;
    avg_ocr_ms: number;
    saved_screenshots: number;
    estimated_saved_tokens: number;
  };
  recent_audit: Array<{
    ts?: string;
    tool?: string;
    status?: string;
    duration_ms?: number;
    target?: { hwnd?: number | null; process?: string; title?: string };
    summary?: string;
  }>;
}

const app = new App({ name: 'win-uia-control-panel', version: '0.1.0' }, {});

let currentState: DashboardState | null = null;
let expandedKeys = new Set<string>(['dsh']);
let activeTab: 'guard' | 'audit' | 'blacklist' = 'guard';
let toastTimer: number | null = null;
let busy = false;

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

function showToast(msg: string) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.add('is-show');
  if (toastTimer !== null) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => el.classList.remove('is-show'), 2100);
}

function formatDuration(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function render(state: DashboardState) {
  currentState = state;

  // Topbar + Killswitch Hero
  const tripped = state.killswitch.tripped;
  const dot = $('statusDot');
  dot.className = `pulse-dot ${tripped ? 'is-tripped' : 'is-ok'}`;
  $('statusSubtitle').textContent = tripped
    ? '急停已熔断 · 所有桌面写入动作已拦截'
    : `保护中 · OCR=${state.settings.ocr_engine.toUpperCase()} · 热重载已就绪`;

  const hero = $('killswitchCard');
  hero.classList.toggle('is-tripped', tripped);
  $('ksEyebrow').textContent = tripped ? '紧急熔断已激活' : '安全护栏运行中';
  $('ksTitle').textContent = tripped ? '全部操控工具已锁定' : '桌面操控已就绪';
  $('ksHotkey').textContent = state.killswitch.hotkey;
  $('ksResume').textContent = state.killswitch.resume_key;
  $('ksBtnLabel').textContent = tripped ? '恢复运行' : '一键急停';

  // Stats
  const st = state.stats;
  $('statSavedShots').textContent = `${st.saved_screenshots} 次`;
  $('statSavedTokens').textContent = `~${formatTokens(st.estimated_saved_tokens)}`;
  const avgMs = st.avg_uia_ms > 0 ? `${Math.round(st.avg_uia_ms)} ms` : '--';
  $('statAvgMs').textContent = avgMs;

  const totalPerc = Math.max(1, st.l1_uia_calls + st.l2_ocr_calls + st.l3_screenshot_calls);
  $('barL1').style.width = `${(st.l1_uia_calls / totalPerc) * 100}%`;
  $('barL2').style.width = `${(st.l2_ocr_calls / totalPerc) * 100}%`;
  $('barL3').style.width = `${(st.l3_screenshot_calls / totalPerc) * 100}%`;
  $('cntL1').textContent = String(st.l1_uia_calls);
  $('cntL2').textContent = String(st.l2_ocr_calls);
  $('cntL3').textContent = String(st.l3_screenshot_calls);
  $('cntBlocked').textContent = String(st.blocked_calls);

  // Master Harness Toggle
  const masterToggle = $<HTMLInputElement>('masterGuardToggle');
  masterToggle.checked = state.self_harness_guard.block_self_harnesses;

  // Approval Mode 3-way Segmented Slider
  const appr = state.approval || { mode: 'auto', timeout_sec: 30, snooze_remaining_sec: 0 };
  const modeOrder = ['auto', 'confirm_actions', 'strict'];
  const mIdx = Math.max(0, modeOrder.indexOf(appr.mode));
  $('modeSlider').style.transform = `translateX(${mIdx * 100}%)`;
  document.querySelectorAll<HTMLButtonElement>('#approvalModeSeg .mode-btn').forEach((btn) => {
    btn.classList.toggle('is-active', btn.dataset.mode === appr.mode);
  });
  const hintMap: Record<string, string> = {
    auto: '全自动放行：零弹窗打断，由黑名单 + Harness 锁 + Ctrl+Alt+F12 急停护航',
    confirm_actions: '只读感知静默放行；点击、输入、热键与批处理从屏幕底部弹出置顶确认卡',
    strict: '严格模式：所有写入动作、切换窗口与截图均从屏幕底部弹出置顶确认卡',
  };
  $('approvalHint').textContent = hintMap[appr.mode] || hintMap.confirm_actions;
  const snoozeWrap = $('snoozeBadge');
  if (appr.snooze_remaining_sec > 0 && appr.mode !== 'auto') {
    snoozeWrap.classList.remove('is-hidden');
    $('snoozeText').textContent = `免确认 ${formatDuration(appr.snooze_remaining_sec)}`;
  } else {
    snoozeWrap.classList.add('is-hidden');
  }

  // Approval global hotkeys & chime sound
  const soundOn = appr.sound_enabled !== false;
  const soundBtn = $<HTMLButtonElement>('soundToggleBtn');
  soundBtn.classList.toggle('is-active', soundOn);
  soundBtn.textContent = soundOn ? '提示音：开' : '提示音：关';

  const allowKey = appr.allow_key || 'Enter';
  const snoozeKey = appr.snooze_key || '5';
  const denyKey = appr.deny_key || 'Esc';
  const hkOptions = [
    'Enter', 'Space', 'Esc', '5', 'Tab',
    'F6', 'F7', 'F8', 'F9', 'F10', 'F11',
    'Alt+Y', 'Alt+N', 'Alt+5', 'Alt+A', 'Alt+S', 'Alt+D', 'Alt+Space',
    'Ctrl+Enter', 'Insert', 'Delete',
  ];
  const syncSelect = (id: string, val: string) => {
    const sel = $<HTMLSelectElement>(id);
    const list = hkOptions.includes(val) ? hkOptions : [val, ...hkOptions];
    if (sel.options.length !== list.length || sel.value !== val) {
      sel.innerHTML = list
        .map((k) => `<option value="${escapeHtml(k)}">${escapeHtml(k)}</option>`)
        .join('');
      sel.value = val;
    }
  };
  syncSelect('hkAllowSelect', allowKey);
  syncSelect('hkSnoozeSelect', snoozeKey);
  syncSelect('hkDenySelect', denyKey);
  document.querySelectorAll<HTMLButtonElement>('#hkPresetGroup .chip-btn').forEach((btn) => {
    const [a, s, d] = (btn.dataset.hkPreset || '').split('|');
    const active =
      a?.toLowerCase() === allowKey.toLowerCase() &&
      s?.toLowerCase() === snoozeKey.toLowerCase() &&
      d?.toLowerCase() === denyKey.toLowerCase();
    btn.classList.toggle('is-active', active);
  });

  // Per-Harness Cards
  renderHarnessList(state);

  // Settings
  const engineBtns = document.querySelectorAll<HTMLButtonElement>('#ocrEngineGroup .chip-btn');
  engineBtns.forEach((btn) => {
    btn.classList.toggle('is-active', btn.dataset.engine === state.settings.ocr_engine);
  });
  const slider = $<HTMLInputElement>('diffSlider');
  if (document.activeElement !== slider) {
    slider.value = String(state.settings.change_threshold_pct);
  }
  $('diffValue').textContent = `${Number(state.settings.change_threshold_pct).toFixed(2)}%`;

  // Audit Feed
  renderAuditList(state);

  // Blacklist
  renderBlacklist(state);
}

function renderHarnessList(state: DashboardState) {
  const container = $('harnessList');
  const masterOn = state.self_harness_guard.block_self_harnesses;
  const html = state.self_harness_guard.targets
    .map((t) => {
      const isExpanded = expandedKeys.has(t.key);
      const isAllowed = !t.currently_blocked;
      let pillClass = 'locked';
      let pillText = '已锁定';
      if (!masterOn) {
        pillClass = 'open';
        pillText = '总开关放行';
      } else if (t.temp_remaining_sec > 0) {
        pillClass = 'temp';
        pillText = `临时放行 ${formatDuration(t.temp_remaining_sec)}`;
      } else if (!t.blocked) {
        pillClass = 'open';
        pillText = '已放行';
      }

      const hostBadge = t.is_current_host
        ? '<span class="host-tag">当前宿主</span>'
        : t.auto_detected
          ? '<span class="host-tag">自动识别</span>'
          : '';

      return `
        <div class="harness-item ${isExpanded ? 'is-expanded' : ''} ${isAllowed ? 'is-allowed' : ''}" data-key="${escapeHtml(t.key)}">
          <div class="harness-main" data-expand="${escapeHtml(t.key)}">
            <div class="harness-left">
              <span class="h-dot"></span>
              <span class="h-name">${escapeHtml(t.label)}</span>
              ${hostBadge}
            </div>
            <div class="harness-right">
              <span class="pill ${pillClass}">${pillText}</span>
              <svg class="chev" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <polyline points="6 9 12 15 18 9" />
              </svg>
            </div>
          </div>
          <div class="harness-drawer">
            <div class="harness-drawer-inner">
              <div class="drawer-content">
                <div class="action-pills">
                  <button class="chip-btn is-lock ${!isAllowed ? 'is-active' : ''}" data-action="lock" data-target="${escapeHtml(t.key)}">锁定保护</button>
                  <button class="chip-btn is-warn" data-action="temp" data-min="5" data-target="${escapeHtml(t.key)}">放行 5 分钟</button>
                  <button class="chip-btn is-warn" data-action="temp" data-min="15" data-target="${escapeHtml(t.key)}">放行 15 分钟</button>
                  <button class="chip-btn is-warn" data-action="temp" data-min="30" data-target="${escapeHtml(t.key)}">放行 30 分钟</button>
                  <button class="chip-btn ${masterOn && !t.blocked ? 'is-active' : ''}" data-action="unlock" data-target="${escapeHtml(t.key)}">长期放行</button>
                </div>
                <div class="drawer-foot">
                  <span class="muted">进程：${escapeHtml(t.processes.join(', ') || '仅关键词')}</span>
                  <button class="link-btn is-danger" data-action="remove" data-target="${escapeHtml(t.key)}">移除条目</button>
                </div>
              </div>
            </div>
          </div>
        </div>
      `;
    })
    .join('');
  container.innerHTML = html;
}

function renderAuditList(state: DashboardState) {
  const list = $('auditList');
  $('auditCountPill').textContent = `${state.recent_audit.length} 条`;
  if (!state.recent_audit.length) {
    list.innerHTML = '<div class="empty-state">暂无操作记录</div>';
    return;
  }

  list.innerHTML = state.recent_audit
    .map((e) => {
      const status = e.status || 'ok';
      const badgeCls =
        status === 'ok' ? 'badge-ok' : status === 'blocked' || status === 'killswitch' ? 'badge-blocked' : 'badge-err';
      const timeStr = (e.ts || '').slice(11, 19);
      const targetProc = e.target?.process || '';
      const targetTitle = e.target?.title || '';
      const targetLabel = targetProc ? `${targetProc} · ${targetTitle}` : e.summary || '';
      const dur = e.duration_ms != null ? `${Math.round(e.duration_ms)}ms` : '';

      return `
        <div class="audit-row">
          <div class="audit-top">
            <span class="pill ${badgeCls}">${escapeHtml(status.toUpperCase())}</span>
            <span class="audit-tool">${escapeHtml(e.tool || '')}</span>
            <span class="audit-dur">${escapeHtml(dur)}</span>
            <span class="audit-time">${escapeHtml(timeStr)}</span>
          </div>
          <div class="audit-sub">${escapeHtml(targetLabel || e.summary || '-')}</div>
        </div>
      `;
    })
    .join('');
}

function renderBlacklist(state: DashboardState) {
  $('procChips').innerHTML = state.blacklist.processes
    .map(
      (p) =>
        `<span class="tag-chip">${escapeHtml(p)}<button class="tag-x" data-rm-proc="${escapeHtml(p)}" title="移除">&times;</button></span>`
    )
    .join('');

  $('kwChips').innerHTML = state.blacklist.keywords
    .map(
      (k) =>
        `<span class="tag-chip">${escapeHtml(k)}<button class="tag-x" data-rm-kw="${escapeHtml(k)}" title="移除">&times;</button></span>`
    )
    .join('');
}

async function loadRunningApps() {
  const listEl = $('runningAppsList');
  listEl.innerHTML = '<span class="muted">正在扫描当前桌面窗口…</span>';
  try {
    const res = await app.callServerTool({ name: 'app_list_running_apps', arguments: {} });
    const apps = ((res?.structuredContent as { running_apps?: RunningAppItem[] } | undefined)?.running_apps) || [];
    if (!apps.length) {
      listEl.innerHTML = '<span class="muted">未检测到可添加的桌面窗口</span>';
      return;
    }
    listEl.innerHTML = apps
      .map((a) => {
        const disabled = a.already_guarded ? 'disabled' : '';
        const suffix = a.already_guarded ? ' · 已保护' : '';
        return `<button class="app-pick-chip" type="button" ${disabled} data-pick-label="${escapeHtml(a.label)}" data-pick-proc="${escapeHtml(a.process_name)}" title="${escapeHtml(a.sample_title)}">+ ${escapeHtml(a.label)}${suffix}</button>`;
      })
      .join('');
  } catch (err) {
    listEl.innerHTML = `<span class="muted">扫描失败: ${escapeHtml(String(err))}</span>`;
  }
}

async function callAppTool(name: string, args: Record<string, unknown>, toastMsg?: string) {
  if (busy) return;
  busy = true;
  try {
    const res = await app.callServerTool({ name, arguments: args });
    if (res?.structuredContent) {
      render(res.structuredContent as unknown as DashboardState);
    }
    if (toastMsg) showToast(toastMsg);
  } catch (err) {
    showToast(`操作失败: ${err instanceof Error ? err.message : String(err)}`);
  } finally {
    busy = false;
  }
}

function switchTab(tab: 'guard' | 'audit' | 'blacklist') {
  activeTab = tab;
  const order = ['guard', 'audit', 'blacklist'];
  const idx = order.indexOf(tab);
  $('segSlider').style.transform = `translateX(${idx * 100}%)`;

  document.querySelectorAll<HTMLButtonElement>('.seg-tab').forEach((btn) => {
    const active = btn.dataset.tab === tab;
    btn.classList.toggle('is-active', active);
    btn.setAttribute('aria-selected', String(active));
  });

  document.querySelectorAll<HTMLElement>('.tab-panel').forEach((panel) => {
    panel.classList.toggle('is-active', panel.id === `tab-${tab}`);
  });
}

function bindEvents() {
  // Tabs
  document.querySelectorAll<HTMLButtonElement>('.seg-tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      const t = btn.dataset.tab as 'guard' | 'audit' | 'blacklist';
      switchTab(t);
    });
  });

  // Refresh button
  $('refreshBtn').addEventListener('click', async () => {
    const btn = $('refreshBtn');
    btn.classList.add('is-spinning');
    await callAppTool('app_get_dashboard', {});
    window.setTimeout(() => btn.classList.remove('is-spinning'), 650);
  });

  // Killswitch button
  $('ksToggleBtn').addEventListener('click', async () => {
    const nextTripped = !(currentState?.killswitch.tripped ?? false);
    await callAppTool(
      'app_set_killswitch',
      { tripped: nextTripped },
      nextTripped ? '已触发急停熔断' : '已恢复桌面操控'
    );
  });

  // Master harness guard toggle
  $<HTMLInputElement>('masterGuardToggle').addEventListener('change', async (ev) => {
    const checked = (ev.target as HTMLInputElement).checked;
    await callAppTool(
      'app_set_harness_target',
      { target: '__master__', blocked: checked },
      checked ? '已开启自身 Harness 总保护' : '已临时放开全部 Harness 保护'
    );
  });

  // 3-way approval mode switcher & bottom popup preview
  $('approvalModeSeg').addEventListener('click', async (ev) => {
    const btn = (ev.target as HTMLElement).closest<HTMLButtonElement>('[data-mode]');
    if (!btn) return;
    const mode = btn.dataset.mode || 'confirm_actions';
    const names: Record<string, string> = {
      auto: '全自动放行',
      confirm_actions: '动作确认模式',
      strict: '严格确认模式',
    };
    await callAppTool('app_set_approval_mode', { mode }, `已切换为 ${names[mode] || mode}`);
  });

  $('clearSnoozeBtn').addEventListener('click', async () => {
    await callAppTool('app_set_approval_mode', { clear_snooze: true }, '已恢复底部操作确认');
  });

  $('soundToggleBtn').addEventListener('click', async () => {
    const cur = latestState?.approval?.sound_enabled !== false;
    await callAppTool(
      'app_set_approval_mode',
      { sound_enabled: !cur },
      !cur ? '已开启弹窗提示音' : '已静音弹窗提示音'
    );
  });

  $('previewPopupBtn').addEventListener('click', async () => {
    showToast('已在屏幕底部弹出预览卡片');
    await callAppTool('app_preview_approval', {});
  });

  $('hkPresetGroup').addEventListener('click', async (ev) => {
    const btn = (ev.target as HTMLElement).closest<HTMLButtonElement>('[data-hk-preset]');
    if (!btn) return;
    const [allow_key, snooze_key, deny_key] = (btn.dataset.hkPreset || '').split('|');
    if (!allow_key || !snooze_key || !deny_key) return;
    await callAppTool(
      'app_set_approval_mode',
      { allow_key, snooze_key, deny_key },
      `放行快捷键已切为 ${allow_key} / ${snooze_key} / ${deny_key}`
    );
  });

  const bindHkSelect = (id: string, field: 'allow_key' | 'snooze_key' | 'deny_key', label: string) => {
    $<HTMLSelectElement>(id).addEventListener('change', async (ev) => {
      const val = (ev.target as HTMLSelectElement).value;
      await callAppTool('app_set_approval_mode', { [field]: val }, `${label}按键已设为 ${val}`);
    });
  };
  bindHkSelect('hkAllowSelect', 'allow_key', '允许放行');
  bindHkSelect('hkSnoozeSelect', 'snooze_key', '5 分免确认');
  bindHkSelect('hkDenySelect', 'deny_key', '拒绝操作');

  // Delegated harness expand + action pills
  $('harnessList').addEventListener('click', async (ev) => {
    const el = ev.target as HTMLElement;
    const actionBtn = el.closest<HTMLButtonElement>('[data-action]');
    if (actionBtn) {
      ev.stopPropagation();
      const target = actionBtn.dataset.target || '';
      const act = actionBtn.dataset.action;
      if (act === 'lock') {
        await callAppTool('app_set_harness_target', { target, blocked: true }, '已锁定保护');
      } else if (act === 'unlock') {
        await callAppTool('app_set_harness_target', { target, blocked: false }, '已设为长期放行');
      } else if (act === 'temp') {
        const min = Number(actionBtn.dataset.min || 15);
        await callAppTool(
          'app_set_harness_target',
          { target, blocked: true, temp_minutes: min },
          `已临时放行 ${min} 分钟，到期自动上锁`
        );
      } else if (act === 'remove') {
        expandedKeys.delete(target);
        await callAppTool('app_remove_harness_target', { target }, '已移除该 Harness 保护条目');
        if ($('addHarnessWrap').classList.contains('is-open')) {
          loadRunningApps();
        }
      }
      return;
    }

    const head = el.closest<HTMLElement>('[data-expand]');
    if (head) {
      const key = head.dataset.expand || '';
      if (expandedKeys.has(key)) expandedKeys.delete(key);
      else expandedKeys.add(key);
      const item = head.closest('.harness-item');
      item?.classList.toggle('is-expanded', expandedKeys.has(key));
    }
  });

  // Add Harness smooth drawer toggle & 1-click running window picker
  $('toggleAddHarnessBtn').addEventListener('click', () => {
    const wrap = $('addHarnessWrap');
    const opening = !wrap.classList.contains('is-open');
    wrap.classList.toggle('is-open', opening);
    if (opening) {
      loadRunningApps();
    }
  });

  $('rescanAppsBtn').addEventListener('click', () => {
    loadRunningApps();
  });

  $('runningAppsList').addEventListener('click', async (ev) => {
    const btn = (ev.target as HTMLElement).closest<HTMLButtonElement>('[data-pick-proc]');
    if (!btn || btn.disabled) return;
    const label = btn.dataset.pickLabel || '';
    const proc = btn.dataset.pickProc || '';
    await callAppTool(
      'app_add_harness_target',
      { label, process_name: proc, keyword: label.length >= 3 ? label.toLowerCase() : '', blocked: true },
      `已将 ${label} 加入保护列表`
    );
    loadRunningApps();
  });

  $('addHarnessForm').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const labelEl = $<HTMLInputElement>('newHarnessLabel');
    const procEl = $<HTMLInputElement>('newHarnessProc');
    const kwEl = $<HTMLInputElement>('newHarnessKw');
    const label = labelEl.value.trim();
    const proc = procEl.value.trim();
    const kw = kwEl.value.trim();
    if (!label || (!proc && !kw)) {
      showToast('请填写名称，以及进程名或关键词至少一项');
      return;
    }
    labelEl.value = '';
    procEl.value = '';
    kwEl.value = '';
    await callAppTool(
      'app_add_harness_target',
      { label, process_name: proc, keyword: kw, blocked: true },
      `已添加 ${label} 并默认锁定`
    );
    loadRunningApps();
  });

  // OCR engine pills
  $('ocrEngineGroup').addEventListener('click', async (ev) => {
    const btn = (ev.target as HTMLElement).closest<HTMLButtonElement>('[data-engine]');
    if (!btn) return;
    const engine = btn.dataset.engine || 'auto';
    await callAppTool('app_update_settings', { ocr_engine: engine }, `OCR 引擎已切换为 ${engine}`);
  });

  // Frame diff slider
  const slider = $<HTMLInputElement>('diffSlider');
  slider.addEventListener('input', () => {
    $('diffValue').textContent = `${Number(slider.value).toFixed(2)}%`;
  });
  slider.addEventListener('change', async () => {
    await callAppTool(
      'app_update_settings',
      { change_threshold_pct: Number(slider.value) },
      `帧差阈值已更新为 ${Number(slider.value).toFixed(2)}%`
    );
  });

  // Blacklist remove & add
  $('procChips').addEventListener('click', async (ev) => {
    const btn = (ev.target as HTMLElement).closest<HTMLButtonElement>('[data-rm-proc]');
    if (!btn) return;
    await callAppTool('app_update_settings', { remove_process: btn.dataset.rmProc }, '已移除进程规则');
  });
  $('kwChips').addEventListener('click', async (ev) => {
    const btn = (ev.target as HTMLElement).closest<HTMLButtonElement>('[data-rm-kw]');
    if (!btn) return;
    await callAppTool('app_update_settings', { remove_keyword: btn.dataset.rmKw }, '已移除关键词规则');
  });

  $('addProcForm').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const inp = $<HTMLInputElement>('addProcInput');
    const val = inp.value.trim();
    if (!val) return;
    inp.value = '';
    await callAppTool('app_update_settings', { add_process: val }, `已拦截进程 ${val}`);
  });

  $('addKwForm').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const inp = $<HTMLInputElement>('addKwInput');
    const val = inp.value.trim();
    if (!val) return;
    inp.value = '';
    await callAppTool('app_update_settings', { add_keyword: val }, `已拦截关键词 ${val}`);
  });
}

// Register MCP App lifecycle handlers BEFORE connect()
app.ontoolresult = (result) => {
  if (result?.structuredContent) {
    render(result.structuredContent as unknown as DashboardState);
  }
};

app.onhostcontextchanged = (ctx) => {
  if (ctx.theme) {
    applyDocumentTheme(ctx.theme);
    document.documentElement.dataset.theme = ctx.theme;
  }
  if (ctx.styles?.variables) {
    applyHostStyleVariables(ctx.styles.variables);
  }
};

bindEvents();

// Connect to Antigravity host and hydrate live dashboard
(async () => {
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) {
    applyDocumentTheme(ctx.theme);
    document.documentElement.dataset.theme = ctx.theme;
  }
  if (ctx?.styles?.variables) {
    applyHostStyleVariables(ctx.styles.variables);
  }
  await callAppTool('app_get_dashboard', {});

  // Smooth live countdown ticker (1s) + background state sync (2.5s)
  window.setInterval(() => {
    if (!currentState) return;
    let needsRefresh = false;
    currentState.self_harness_guard.targets.forEach((t) => {
      if (t.temp_remaining_sec > 0) {
        t.temp_remaining_sec -= 1;
        if (t.temp_remaining_sec === 0) needsRefresh = true;
      }
    });
    if (currentState.approval && currentState.approval.snooze_remaining_sec > 0) {
      currentState.approval.snooze_remaining_sec -= 1;
      if (currentState.approval.snooze_remaining_sec === 0) {
        needsRefresh = true;
      } else if (activeTab === 'guard') {
        $('snoozeText').textContent = `免确认 ${formatDuration(currentState.approval.snooze_remaining_sec)}`;
      }
    }
    if (needsRefresh) {
      callAppTool('app_get_dashboard', {});
    } else if (activeTab === 'guard') {
      // Update only countdown pills smoothly without tearing down DOM transitions
      currentState.self_harness_guard.targets.forEach((t) => {
        if (t.temp_remaining_sec > 0) {
          const item = document.querySelector(`.harness-item[data-key="${CSS.escape(t.key)}"] .pill`);
          if (item) item.textContent = `临时放行 ${formatDuration(t.temp_remaining_sec)}`;
        }
      });
    }
  }, 1000);

  window.setInterval(() => {
    if (!busy && document.visibilityState === 'visible') {
      callAppTool('app_get_dashboard', {});
    }
  }, 2500);
})();
