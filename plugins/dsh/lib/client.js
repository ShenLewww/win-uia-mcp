// lib/client.js — DSH Native Web UI Plugin for WinUIA Desktop Control Center.
// Zero build step: uses DSH's window.__ModuleLoader__.load and host-provided React.

window.__ModuleLoader__.load({
  id: 'dsh-win-uia',
  factory: (require) => {
    const module = { exports: {} };
    const exports = module.exports;
    const React = require('react');
    const h = React.createElement;
    const { useState, useEffect, useCallback, useRef } = React;

    const NS = 'dsh-win-uia';
    const PANEL_ID = 'dsh-win-uia';
    const STYLE_ID = 'dsh-win-uia-styles';

    const LOCALES = {
      zh: {
        nav: '桌面操控',
        settingsTab: 'WinUIA 桌面操控',
      },
      en: {
        nav: 'Desktop',
        settingsTab: 'WinUIA Control',
      },
    };

    const CSS = `
      .dwu-wrap {
        --dwu-bg1: var(--bg-primary, var(--color-bg-primary, #13151a));
        --dwu-bg2: var(--bg-secondary, var(--color-bg-secondary, #1b1e26));
        --dwu-bg3: var(--bg-tertiary, var(--color-bg-tertiary, #252a36));
        --dwu-fg1: var(--text-primary, var(--color-text-primary, #f1f4f9));
        --dwu-fg2: var(--text-secondary, var(--color-text-secondary, #9aa3b2));
        --dwu-fg3: var(--text-tertiary, var(--color-text-tertiary, #6d7686));
        --dwu-bd1: var(--border-color, rgba(148, 163, 184, 0.16));
        --dwu-bd2: rgba(148, 163, 184, 0.08);
        --dwu-ok: #10b981;
        --dwu-ok-s: rgba(16, 185, 129, 0.13);
        --dwu-warn: #f59e0b;
        --dwu-warn-s: rgba(245, 158, 11, 0.14);
        --dwu-err: #ef4444;
        --dwu-err-s: rgba(239, 68, 68, 0.13);
        --dwu-acc: #3b82f6;
        --dwu-acc-s: rgba(59, 130, 246, 0.13);
        --dwu-ease: cubic-bezier(0.22, 1, 0.36, 1);

        width: 100%;
        height: 100%;
        overflow-y: auto;
        color: var(--dwu-fg1);
        font-size: 13px;
        line-height: 1.5;
        padding: 24px 28px 48px;
        box-sizing: border-box;
      }
      @media (prefers-color-scheme: light) {
        html:not([data-theme="dark"]):not(.dark) .dwu-wrap {
          --dwu-bg1: var(--bg-primary, #ffffff);
          --dwu-bg2: var(--bg-secondary, #f7f8fa);
          --dwu-bg3: var(--bg-tertiary, #eef0f5);
          --dwu-fg1: var(--text-primary, #14171f);
          --dwu-fg2: var(--text-secondary, #5a6270);
          --dwu-fg3: var(--text-tertiary, #8c95a4);
          --dwu-bd1: var(--border-color, rgba(15, 23, 42, 0.09));
          --dwu-bd2: rgba(15, 23, 42, 0.05);
        }
      }
      .dwu-inner {
        max-width: 1020px;
        margin: 0 auto;
        display: flex;
        flex-direction: column;
        gap: 16px;
      }
      .dwu-top {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
      }
      .dwu-brand {
        display: flex;
        align-items: center;
        gap: 12px;
      }
      .dwu-dot {
        width: 10px;
        height: 10px;
        border-radius: 50%;
        flex-shrink: 0;
        background: var(--dwu-ok);
        box-shadow: 0 0 0 4px var(--dwu-ok-s);
        transition: all 300ms var(--dwu-ease);
      }
      .dwu-dot.is-tripped {
        background: var(--dwu-err);
        box-shadow: 0 0 0 4px var(--dwu-err-s);
        animation: dwuPulse 1.8s ease-in-out infinite;
      }
      @keyframes dwuPulse {
        0%, 100% { box-shadow: 0 0 0 3px var(--dwu-err-s); }
        50% { box-shadow: 0 0 0 9px rgba(239, 68, 68, 0.04); }
      }
      .dwu-h1 { font-size: 18px; font-weight: 650; margin: 0; letter-spacing: -0.02em; }
      .dwu-sub { font-size: 12px; color: var(--dwu-fg2); margin: 2px 0 0; }
      .dwu-icon-btn {
        width: 32px; height: 32px; border-radius: 10px; border: 1px solid var(--dwu-bd1);
        background: var(--dwu-bg2); color: var(--dwu-fg2); cursor: pointer;
        display: inline-flex; align-items: center; justify-content: center;
        transition: transform 220ms var(--dwu-ease), background 200ms, color 200ms;
      }
      .dwu-icon-btn:hover { background: var(--dwu-bg3); color: var(--dwu-fg1); }
      .dwu-icon-btn:active { transform: scale(0.92); }
      .dwu-icon-btn.is-spin svg { animation: dwuSpin 620ms var(--dwu-ease); }
      @keyframes dwuSpin { from { transform: rotate(0); } to { transform: rotate(360deg); } }

      .dwu-hero {
        display: flex; align-items: center; justify-content: space-between; gap: 16px;
        padding: 16px 20px; border-radius: 16px;
        background: var(--dwu-bg2); border: 1px solid var(--dwu-bd1);
        transition: border-color 320ms var(--dwu-ease), background 320ms var(--dwu-ease), box-shadow 320ms var(--dwu-ease);
      }
      .dwu-hero.is-tripped {
        border-color: rgba(239, 68, 68, 0.45);
        background: linear-gradient(135deg, rgba(239, 68, 68, 0.1), var(--dwu-bg2) 65%);
        box-shadow: 0 10px 26px -14px rgba(239, 68, 68, 0.45);
      }
      .dwu-eyebrow { font-size: 11px; font-weight: 650; color: var(--dwu-ok); }
      .dwu-hero.is-tripped .dwu-eyebrow { color: var(--dwu-err); }
      .dwu-hero-title { font-size: 16px; font-weight: 650; margin-top: 2px; }
      .dwu-hero-meta { font-size: 12px; color: var(--dwu-fg2); margin-top: 5px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
      .dwu-kbd {
        font-family: ui-monospace, Consolas, monospace; font-size: 11px;
        padding: 1px 7px; border-radius: 6px; background: var(--dwu-bg3);
        border: 1px solid var(--dwu-bd1); color: var(--dwu-fg1);
      }
      .dwu-ks-btn {
        border: none; border-radius: 999px; padding: 10px 22px; font-size: 13px; font-weight: 650;
        cursor: pointer; color: #fff; background: var(--dwu-err);
        box-shadow: 0 6px 16px -6px rgba(239, 68, 68, 0.55);
        transition: transform 220ms var(--dwu-ease), background 240ms var(--dwu-ease);
      }
      .dwu-ks-btn:hover { transform: translateY(-1px); }
      .dwu-ks-btn:active { transform: scale(0.96); }
      .dwu-hero.is-tripped .dwu-ks-btn { background: var(--dwu-ok); box-shadow: 0 6px 16px -6px rgba(16, 185, 129, 0.55); }

      .dwu-stats {
        display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px;
      }
      @media (max-width: 720px) { .dwu-stats { grid-template-columns: repeat(2, 1fr); } }
      .dwu-stat {
        padding: 12px 14px; border-radius: 12px; background: var(--dwu-bg2);
        border: 1px solid var(--dwu-bd1); display: flex; flex-direction: column; gap: 3px;
        transition: transform 240ms var(--dwu-ease);
      }
      .dwu-stat:hover { transform: translateY(-1px); }
      .dwu-stat-lbl { font-size: 11px; color: var(--dwu-fg2); }
      .dwu-stat-val { font-size: 18px; font-weight: 650; font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }

      .dwu-bar-wrap { display: flex; flex-direction: column; gap: 6px; }
      .dwu-bar { height: 6px; border-radius: 999px; background: var(--dwu-bg3); overflow: hidden; display: flex; gap: 2px; }
      .dwu-bar-seg { height: 100%; border-radius: 999px; transition: width 550ms var(--dwu-ease); }
      .dwu-legend { display: flex; gap: 14px; font-size: 11.5px; color: var(--dwu-fg2); flex-wrap: wrap; }
      .dwu-legend b { color: var(--dwu-fg1); font-variant-numeric: tabular-nums; }
      .dwu-ldot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 5px; vertical-align: middle; }

      .dwu-tabs {
        position: relative; display: grid; grid-template-columns: repeat(4, 1fr);
        padding: 3px; border-radius: 12px; background: var(--dwu-bg2); border: 1px solid var(--dwu-bd1);
      }
      .dwu-tab-slider {
        position: absolute; top: 3px; left: 3px; bottom: 3px;
        width: calc((100% - 6px) / 4); border-radius: 9px;
        background: var(--dwu-bg1); border: 1px solid var(--dwu-bd1);
        box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);
        transition: transform 340ms var(--dwu-ease); pointer-events: none;
      }
      .dwu-tab {
        position: relative; z-index: 1; border: none; background: transparent;
        color: var(--dwu-fg2); font-size: 12.5px; font-weight: 500; padding: 8px 6px;
        border-radius: 9px; cursor: pointer; transition: color 220ms var(--dwu-ease);
      }
      .dwu-tab.is-active { color: var(--dwu-fg1); font-weight: 650; }

      .dwu-grid-2 {
        display: grid; grid-template-columns: 1.05fr 1fr; gap: 14px;
        animation: dwuReveal 300ms var(--dwu-ease) both;
      }
      @media (max-width: 820px) { .dwu-grid-2 { grid-template-columns: 1fr; } }
      .dwu-col { display: flex; flex-direction: column; gap: 14px; animation: dwuReveal 300ms var(--dwu-ease) both; }
      @keyframes dwuReveal { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: translateY(0); } }

      .dwu-card {
        background: var(--dwu-bg2); border: 1px solid var(--dwu-bd1);
        border-radius: 15px; padding: 16px; display: flex; flex-direction: column; gap: 12px;
      }
      .dwu-card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }
      .dwu-card-head h2 { font-size: 14px; font-weight: 650; margin: 0; }
      .dwu-muted { font-size: 11.5px; color: var(--dwu-fg2); margin-top: 2px; }

      /* Workspace Policy Matrix */
      .dwu-ws-list { display: flex; flex-direction: column; gap: 8px; }
      .dwu-ws-row {
        display: flex; align-items: center; justify-content: space-between; gap: 10px;
        padding: 10px 12px; border-radius: 11px; background: var(--dwu-bg1); border: 1px solid var(--dwu-bd1);
        transition: border-color 220ms var(--dwu-ease);
      }
      .dwu-ws-info { min-width: 0; }
      .dwu-ws-name { font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
      .dwu-ws-path { font-size: 11px; color: var(--dwu-fg3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 210px; }
      .dwu-seg3 {
        display: inline-flex; padding: 2px; border-radius: 9px;
        background: var(--dwu-bg2); border: 1px solid var(--dwu-bd1); gap: 2px; flex-shrink: 0;
      }
      .dwu-seg3 button {
        border: none; background: transparent; color: var(--dwu-fg2); font-size: 11px; font-weight: 500;
        padding: 4px 8px; border-radius: 7px; cursor: pointer;
        transition: background 220ms var(--dwu-ease), color 220ms var(--dwu-ease), transform 160ms;
      }
      .dwu-seg3 button:active { transform: scale(0.95); }
      .dwu-seg3 button.is-full { background: var(--dwu-ok-s); color: var(--dwu-ok); font-weight: 650; }
      .dwu-seg3 button.is-readonly { background: var(--dwu-warn-s); color: var(--dwu-warn); font-weight: 650; }
      .dwu-seg3 button.is-disabled { background: var(--dwu-err-s); color: var(--dwu-err); font-weight: 650; }
      .dwu-seg3 button.is-acc { background: var(--dwu-acc-s); color: var(--dwu-acc); font-weight: 650; }

      /* Harness Accordion */
      .dwu-h-item {
        border-radius: 11px; background: var(--dwu-bg1); border: 1px solid var(--dwu-bd1);
        overflow: hidden; transition: border-color 240ms var(--dwu-ease);
      }
      .dwu-h-item.is-open { border-color: rgba(245, 158, 11, 0.42); }
      .dwu-h-head {
        display: flex; align-items: center; justify-content: space-between; gap: 8px;
        padding: 10px 12px; cursor: pointer; user-select: none;
        transition: background 180ms;
      }
      .dwu-h-head:hover { background: var(--dwu-bg2); }
      .dwu-drawer { display: grid; grid-template-rows: 0fr; transition: grid-template-rows 320ms var(--dwu-ease); }
      .dwu-drawer.is-exp { grid-template-rows: 1fr; }
      .dwu-drawer-in { overflow: hidden; }
      .dwu-drawer-body { padding: 9px 12px 11px; border-top: 1px solid var(--dwu-bd2); display: flex; flex-direction: column; gap: 8px; }

      .dwu-pill {
        font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 999px;
        font-variant-numeric: tabular-nums;
      }
      .dwu-pill.ok { background: var(--dwu-ok-s); color: var(--dwu-ok); }
      .dwu-pill.warn { background: var(--dwu-warn-s); color: var(--dwu-warn); }
      .dwu-pill.err { background: var(--dwu-err-s); color: var(--dwu-err); }
      .dwu-pill.acc { background: var(--dwu-acc-s); color: var(--dwu-acc); }
      .dwu-pill.sub { background: var(--dwu-bg3); color: var(--dwu-fg2); }

      .dwu-chips { display: flex; flex-wrap: wrap; gap: 6px; }
      .dwu-chip-btn {
        border: 1px solid var(--dwu-bd1); background: var(--dwu-bg2); color: var(--dwu-fg2);
        border-radius: 999px; padding: 4px 10px; font-size: 11.5px; cursor: pointer;
        transition: transform 180ms var(--dwu-ease), background 180ms, color 180ms, border-color 180ms;
      }
      .dwu-chip-btn:hover:not(:disabled) { background: var(--dwu-bg3); color: var(--dwu-fg1); }
      .dwu-chip-btn:active:not(:disabled) { transform: scale(0.95); }
      .dwu-chip-btn.is-active { background: var(--dwu-acc-s); border-color: rgba(59, 130, 246, 0.4); color: var(--dwu-acc); font-weight: 600; }
      .dwu-chip-btn:disabled { opacity: 0.45; cursor: default; }

      .dwu-link { border: none; background: transparent; color: var(--dwu-acc); font-size: 11.5px; font-weight: 600; cursor: pointer; padding: 2px 4px; }
      .dwu-link.err { color: var(--dwu-err); }

      .dwu-ghost-add {
        width: 100%; padding: 8px; border-radius: 10px; border: 1px dashed var(--dwu-bd1);
        background: transparent; color: var(--dwu-fg2); font-size: 12px; font-weight: 600;
        cursor: pointer; transition: all 200ms var(--dwu-ease);
      }
      .dwu-ghost-add:hover { border-color: var(--dwu-acc); color: var(--dwu-fg1); background: var(--dwu-bg1); }

      .dwu-form-row { display: flex; gap: 6px; flex-wrap: wrap; }
      .dwu-input {
        flex: 1; min-width: 120px; padding: 7px 10px; border-radius: 9px;
        border: 1px solid var(--dwu-bd1); background: var(--dwu-bg1); color: var(--dwu-fg1);
        font-size: 12px; outline: none;
      }
      .dwu-input:focus { border-color: var(--dwu-acc); }
      .dwu-btn-pri {
        border: none; border-radius: 9px; padding: 7px 14px; background: var(--dwu-acc);
        color: #fff; font-size: 12px; font-weight: 600; cursor: pointer;
        transition: transform 160ms var(--dwu-ease);
      }
      .dwu-btn-pri:active { transform: scale(0.96); }

      .dwu-audit-row {
        padding: 9px 11px; border-radius: 10px; background: var(--dwu-bg1); border: 1px solid var(--dwu-bd2);
        display: flex; flex-direction: column; gap: 3px;
      }
      .dwu-audit-top { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
      .dwu-mono { font-family: ui-monospace, Consolas, monospace; font-size: 11.5px; font-weight: 600; }

      .dwu-check-row {
        display: flex; align-items: center; justify-content: space-between; gap: 10px;
        padding: 10px 12px; border-radius: 10px; background: var(--dwu-bg1); border: 1px solid var(--dwu-bd1);
      }
      .dwu-toast {
        position: fixed; left: 50%; bottom: 22px; transform: translate(-50%, 14px); opacity: 0;
        pointer-events: none; background: var(--dwu-fg1); color: var(--dwu-bg1);
        padding: 8px 16px; border-radius: 999px; font-size: 12px; font-weight: 600;
        box-shadow: 0 10px 28px rgba(0, 0, 0, 0.25); transition: all 260ms var(--dwu-ease); z-index: 9999;
      }
      .dwu-toast.is-show { opacity: 1; transform: translate(-50%, 0); }

      .dwu-hk-box {
        display: flex; flex-direction: column; gap: 8px;
        padding-top: 8px; border-top: 1px solid var(--dwu-bd2);
      }
      .dwu-hk-head {
        display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
      }
      .dwu-hk-grid {
        display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 7px;
      }
      .dwu-hk-cell {
        display: flex; flex-direction: column; gap: 4px;
      }
      .dwu-hk-cell label {
        font-size: 11px; color: var(--dwu-fg2); font-weight: 500;
      }
      .dwu-select {
        width: 100%; padding: 5px 8px; border-radius: 8px;
        border: 1px solid var(--dwu-bd1); background: var(--dwu-bg1); color: var(--dwu-fg1);
        font-size: 11.5px; font-family: ui-monospace, Consolas, monospace; font-weight: 600;
        outline: none; cursor: pointer;
        transition: border-color 180ms var(--dwu-ease);
      }
      .dwu-select:focus { border-color: var(--dwu-acc); }
    `;

    function installStyles() {
      if (document.getElementById(STYLE_ID)) return () => {};
      const el = document.createElement('style');
      el.id = STYLE_ID;
      el.textContent = CSS;
      document.head.appendChild(el);
      return () => el.remove();
    }

    function fmtTimer(sec) {
      const m = Math.floor(sec / 60);
      const s = sec % 60;
      return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    }

    function fmtTokens(n) {
      if (n >= 1000000) return `${(n / 1000000).toFixed(1)}M`;
      if (n >= 1000) return `${(n / 1000).toFixed(1)}K`;
      return String(n || 0);
    }

    function SidebarIcon(props) {
      const size = (props && props.size) || 16;
      return h(
        'svg',
        { viewBox: '0 0 24 24', width: size, height: size, fill: 'none', stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round', strokeLinejoin: 'round' },
        h('rect', { x: 3, y: 4, width: 18, height: 12, rx: 2.5 }),
        h('path', { d: 'M3 8.5h18' }),
        h('path', { d: 'M11 13l5 2.5-2.3.9-.9 2.3L11 13z', fill: 'currentColor', stroke: 'none' })
      );
    }

    async function apiGet(path) {
      const r = await fetch(`/dsh-win-uia/api/${path}`, { cache: 'no-store' });
      return r.json();
    }

    async function apiPost(path, body = {}) {
      const r = await fetch(`/dsh-win-uia/api/${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      return r.json();
    }

    function WinUiaMainPanel() {
      const [data, setData] = useState(null);
      const [tab, setTab] = useState('control');
      const [expanded, setExpanded] = useState({ dsh: true });
      const [addOpen, setAddOpen] = useState(false);
      const [runningApps, setRunningApps] = useState([]);
      const [newLabel, setNewLabel] = useState('');
      const [newProc, setNewProc] = useState('');
      const [newKw, setNewKw] = useState('');
      const [addProcText, setAddProcText] = useState('');
      const [addKwText, setAddKwText] = useState('');
      const [diag, setDiag] = useState(null);
      const [spinning, setSpinning] = useState(false);
      const [toast, setToast] = useState('');
      const toastRef = useRef(null);

      const flash = useCallback((msg) => {
        setToast(msg);
        if (toastRef.current) clearTimeout(toastRef.current);
        toastRef.current = setTimeout(() => setToast(''), 2200);
      }, []);

      const refresh = useCallback(async () => {
        try {
          const res = await apiGet('state');
          if (res && res.ok) setData(res);
        } catch {
          // ignore transient
        }
      }, []);

      const loadRunningApps = useCallback(async () => {
        try {
          const res = await apiGet('running-apps');
          if (res?.ok && Array.isArray(res.data?.running_apps)) {
            setRunningApps(res.data.running_apps);
          }
        } catch {
          // ignore
        }
      }, []);

      const runDiag = useCallback(async () => {
        try {
          const res = await apiPost('diagnose', {});
          setDiag(res);
          flash(res.allOk ? '体检全部通过' : '发现待处理项，请查看下方列表');
        } catch (e) {
          flash(`体检失败: ${e.message}`);
        }
      }, [flash]);

      useEffect(() => {
        refresh();
        const t = setInterval(refresh, 2500);
        return () => clearInterval(t);
      }, [refresh]);

      useEffect(() => {
        if (tab === 'health' && !diag) runDiag();
      }, [tab, diag, runDiag]);

      const postAndUpdate = async (ep, body, msg) => {
        const res = await apiPost(ep, body);
        if (res && res.ok) {
          setData(res);
          if (msg) flash(msg);
        } else {
          flash(res?.error || '操作失败');
        }
      };

      const dash = data?.dashboard;
      const ks = dash?.killswitch || { tripped: false, hotkey: 'CTRL+ALT+F12', resume_key: 'ESC' };
      const appr = dash?.approval || {
        mode: 'confirm_actions',
        timeout_sec: 30,
        snooze_remaining_sec: 0,
        allow_key: 'Enter',
        snooze_key: '5',
        deny_key: 'Esc',
      };
      const allowKey = appr.allow_key || 'Enter';
      const snoozeKey = appr.snooze_key || '5';
      const denyKey = appr.deny_key || 'Esc';
      const soundOn = appr.sound_enabled !== false;
      const HK_PRESETS = [
        { id: 'simple', label: 'Enter / 5 / Esc', allow_key: 'Enter', snooze_key: '5', deny_key: 'Esc' },
        { id: 'alt', label: 'Alt+Y / Alt+5 / Alt+N', allow_key: 'Alt+Y', snooze_key: 'Alt+5', deny_key: 'Alt+N' },
        { id: 'fn', label: 'F8 / F9 / F10', allow_key: 'F8', snooze_key: 'F9', deny_key: 'F10' },
      ];
      const HK_OPTIONS = [
        'Enter', 'Space', 'Esc', '5', 'Tab',
        'F6', 'F7', 'F8', 'F9', 'F10', 'F11',
        'Alt+Y', 'Alt+N', 'Alt+5', 'Alt+A', 'Alt+S', 'Alt+D', 'Alt+Space',
        'Ctrl+Enter', 'Insert', 'Delete',
      ];
      const ensureOpt = (val) => (HK_OPTIONS.includes(val) ? HK_OPTIONS : [val, ...HK_OPTIONS]);
      const stats = dash?.stats || {
        l1_uia_calls: 0, l2_ocr_calls: 0, l3_screenshot_calls: 0,
        blocked_calls: 0, saved_screenshots: 0, estimated_saved_tokens: 0, avg_uia_ms: 0,
      };
      const wsInfo = data?.workspaces || { defaultPolicy: 'full', workspaces: [] };

      const totalPerc = Math.max(1, stats.l1_uia_calls + stats.l2_ocr_calls + stats.l3_screenshot_calls);
      // Rough RMB vision savings estimate (~0.015 RMB per avoided 1280px image token bundle)
      const estSavedRmb = (stats.saved_screenshots * 0.015).toFixed(2);
      const tabOrder = ['control', 'telemetry', 'audit', 'health'];
      const tabIdx = Math.max(0, tabOrder.indexOf(tab));

      return h(
        'div',
        { className: 'dwu-wrap' },
        h(
          'div',
          { className: 'dwu-inner' },

          // Top bar
          h(
            'div',
            { className: 'dwu-top' },
            h(
              'div',
              { className: 'dwu-brand' },
              h('span', { className: `dwu-dot ${ks.tripped ? 'is-tripped' : ''}` }),
              h(
                'div',
                null,
                h('h1', { className: 'dwu-h1' }, 'WinUIA 桌面操控中心'),
                h(
                  'p',
                  { className: 'dwu-sub' },
                  ks.tripped
                    ? '全局急停已熔断 · 所有桌面写入动作已拦截'
                    : `DSH 专属面板 · 引擎=${(dash?.settings?.ocr_engine || 'auto').toUpperCase()} · 与 Antigravity / AstrBot 共享热重载护栏`
                )
              )
            ),
            h(
              'button',
              {
                className: `dwu-icon-btn ${spinning ? 'is-spin' : ''}`,
                title: '刷新状态',
                onClick: async () => {
                  setSpinning(true);
                  await refresh();
                  setTimeout(() => setSpinning(false), 620);
                },
              },
              h(
                'svg',
                { viewBox: '0 0 24 24', width: 16, height: 16, fill: 'none', stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round', strokeLinejoin: 'round' },
                h('path', { d: 'M21 12a9 9 0 1 1-2.64-6.36' }),
                h('polyline', { points: '21 3 21 9 15 9' })
              )
            )
          ),

          // Marketplace Onboarding Banner (shown only if core or DSH MCP isn't set up yet)
          data && (!data.coreInstalled || !data.dshMcpMounted)
            ? h(
                'section',
                { className: 'dwu-card', style: { borderColor: 'rgba(59, 130, 246, 0.35)' } },
                h(
                  'div',
                  { className: 'dwu-card-head' },
                  h(
                    'div',
                    null,
                    h('h2', null, !data.coreInstalled ? '首次使用：安装 WinUIA Python 核心' : '最后一步：挂载 win-uia-mcp 到 DSH'),
                    h(
                      'p',
                      { className: 'dwu-muted' },
                      !data.coreInstalled
                        ? '在 PowerShell 中运行以下两行命令安装核心，完成后点右上角刷新即可自动识别：'
                        : '已检测到本地核心环境，点击右侧按钮即可自动写入 ~/.dsh/cordis.patch.yml（写前自动备份），重启 DSH 生效。'
                    )
                  ),
                  data.coreInstalled && !data.dshMcpMounted
                    ? h(
                        'button',
                        {
                          className: 'dwu-btn-pri',
                          onClick: () =>
                            postAndUpdate('mount-mcp', {}, '已写入 ~/.dsh/cordis.patch.yml，请重启 DSH 生效'),
                        },
                        '一键挂载到 DSH'
                      )
                    : null
                ),
                !data.coreInstalled
                  ? h(
                      'pre',
                      {
                        className: 'dwu-mono',
                        style: {
                          margin: 0,
                          padding: '10px 12px',
                          borderRadius: '10px',
                          background: 'var(--dwu-bg1)',
                          border: '1px solid var(--dwu-bd1)',
                          overflowX: 'auto',
                          whiteSpace: 'pre-wrap',
                          userSelect: 'all',
                        },
                      },
                      'git clone https://github.com/ShenLewww/win-uia-mcp.git "$HOME\\.win-uia-mcp"\nuv sync --directory "$HOME\\.win-uia-mcp" --python 3.12 --extra ocr'
                    )
                  : null
              )
            : null,

          // Hero Killswitch
          h(
            'section',
            { className: `dwu-hero ${ks.tripped ? 'is-tripped' : ''}` },
            h(
              'div',
              null,
              h('div', { className: 'dwu-eyebrow' }, ks.tripped ? '紧急熔断已激活' : '安全护栏运行中'),
              h('div', { className: 'dwu-hero-title' }, ks.tripped ? '全部桌面操控工具已锁定' : 'Windows 桌面操控已就绪'),
              h(
                'div',
                { className: 'dwu-hero-meta' },
                h('span', { className: 'dwu-kbd' }, ks.hotkey),
                '全局急停 · ',
                h('span', { className: 'dwu-kbd' }, ks.resume_key),
                '按一次解除'
              )
            ),
            h(
              'button',
              {
                className: 'dwu-ks-btn',
                onClick: () =>
                  postAndUpdate(
                    'killswitch',
                    { tripped: !ks.tripped },
                    !ks.tripped ? '已触发全局急停熔断' : '已解除急停，恢复桌面操控'
                  ),
              },
              ks.tripped ? '恢复运行' : '一键急停'
            )
          ),

          // 4-Tile DSH Telemetry Strip
          h(
            'section',
            { className: 'dwu-stats' },
            h('div', { className: 'dwu-stat' }, h('span', { className: 'dwu-stat-lbl' }, '已省多模态截图'), h('strong', { className: 'dwu-stat-val' }, `${stats.saved_screenshots} 次`)),
            h('div', { className: 'dwu-stat' }, h('span', { className: 'dwu-stat-lbl' }, '估算省图片 Token'), h('strong', { className: 'dwu-stat-val' }, `~${fmtTokens(stats.estimated_saved_tokens)}`)),
            h('div', { className: 'dwu-stat' }, h('span', { className: 'dwu-stat-lbl' }, '估算省视觉费用'), h('strong', { className: 'dwu-stat-val' }, `¥${estSavedRmb}`)),
            h('div', { className: 'dwu-stat' }, h('span', { className: 'dwu-stat-lbl' }, '平均 L1 感知耗时'), h('strong', { className: 'dwu-stat-val' }, stats.avg_uia_ms > 0 ? `${Math.round(stats.avg_uia_ms)} ms` : '--'))
          ),

          // 3-Layer Distribution Bar
          h(
            'div',
            { className: 'dwu-bar-wrap' },
            h(
              'div',
              { className: 'dwu-bar' },
              h('div', { className: 'dwu-bar-seg', style: { width: `${(stats.l1_uia_calls / totalPerc) * 100}%`, background: 'var(--dwu-ok)' } }),
              h('div', { className: 'dwu-bar-seg', style: { width: `${(stats.l2_ocr_calls / totalPerc) * 100}%`, background: 'var(--dwu-acc)' } }),
              h('div', { className: 'dwu-bar-seg', style: { width: `${(stats.l3_screenshot_calls / totalPerc) * 100}%`, background: 'var(--dwu-warn)' } })
            ),
            h(
              'div',
              { className: 'dwu-legend' },
              h('span', null, h('i', { className: 'dwu-ldot', style: { background: 'var(--dwu-ok)' } }), 'L1 UIA ', h('b', null, stats.l1_uia_calls)),
              h('span', null, h('i', { className: 'dwu-ldot', style: { background: 'var(--dwu-acc)' } }), 'L2 原生 WinRT OCR ', h('b', null, stats.l2_ocr_calls)),
              h('span', null, h('i', { className: 'dwu-ldot', style: { background: 'var(--dwu-warn)' } }), 'L3 截图兜底 ', h('b', null, stats.l3_screenshot_calls)),
              h('span', { style: { marginLeft: 'auto' } }, '护栏拦截 ', h('b', null, stats.blocked_calls))
            )
          ),

          // Sliding 4-Tab Bar
          h(
            'nav',
            { className: 'dwu-tabs' },
            h('div', { className: 'dwu-tab-slider', style: { transform: `translateX(${tabIdx * 100}%)` } }),
            h('button', { className: `dwu-tab ${tab === 'control' ? 'is-active' : ''}`, onClick: () => setTab('control') }, '工作区与护栏'),
            h('button', { className: `dwu-tab ${tab === 'telemetry' ? 'is-active' : ''}`, onClick: () => setTab('telemetry') }, '感知与引擎'),
            h('button', { className: `dwu-tab ${tab === 'audit' ? 'is-active' : ''}`, onClick: () => setTab('audit') }, `实时操作流 (${(dash?.recent_audit || []).length})`),
            h('button', { className: `dwu-tab ${tab === 'health' ? 'is-active' : ''}`, onClick: () => setTab('health') }, '黑名单与体检')
          ),

          // TAB 1: DSH Workspaces + Approval Mode + Self-Harness Guard
          tab === 'control' &&
            h(
              'div',
              { className: 'dwu-grid-2' },

              // Left column: DSH-Exclusive Per-Workspace Policy Matrix
              h(
                'div',
                { className: 'dwu-col' },
                h(
                  'div',
                  { className: 'dwu-card' },
                  h(
                    'div',
                    { className: 'dwu-card-head' },
                    h(
                      'div',
                      null,
                      h('h2', null, 'DSH 工作区桌面权限（专属）'),
                      h('p', { className: 'dwu-muted' }, '按不同工作区自动限制小深的桌面权限，无需切换全局配置')
                    ),
                    h('span', { className: 'dwu-pill acc' }, '实时拦截')
                  ),
                  h(
                    'div',
                    { className: 'dwu-ws-list' },
                    // Default fallback policy row
                    h(
                      'div',
                      { className: 'dwu-ws-row' },
                      h(
                        'div',
                        { className: 'dwu-ws-info' },
                        h('div', { className: 'dwu-ws-name' }, '未分组 / 默认工作区策略'),
                        h('div', { className: 'dwu-ws-path' }, '新会话或未单独设定的工作区')
                      ),
                      h(
                        'div',
                        { className: 'dwu-seg3' },
                        ['full', 'readonly', 'disabled'].map((p) =>
                          h(
                            'button',
                            {
                              key: p,
                              className: wsInfo.defaultPolicy === p ? `is-${p}` : '',
                              onClick: () => postAndUpdate('workspace-policy', { workspaceId: '__default__', policy: p }, '默认工作区策略已更新'),
                            },
                            p === 'full' ? '完整' : p === 'readonly' ? '只读' : '禁用'
                          )
                        )
                      )
                    ),
                    ...(wsInfo.workspaces || []).map((ws) =>
                      h(
                        'div',
                        { key: ws.id, className: 'dwu-ws-row' },
                        h(
                          'div',
                          { className: 'dwu-ws-info' },
                          h('div', { className: 'dwu-ws-name' }, ws.title),
                          h('div', { className: 'dwu-ws-path', title: ws.path }, ws.path)
                        ),
                        h(
                          'div',
                          { className: 'dwu-seg3' },
                          ['full', 'readonly', 'disabled'].map((p) =>
                            h(
                              'button',
                              {
                                key: p,
                                className: ws.policy === p ? `is-${p}` : '',
                                onClick: () =>
                                  postAndUpdate(
                                    'workspace-policy',
                                    { workspaceId: ws.id, policy: p },
                                    `工作区「${ws.title}」已切换为${p === 'full' ? '完整操控' : p === 'readonly' ? '仅只读感知' : '禁用'}`
                                  ),
                              },
                              p === 'full' ? '完整' : p === 'readonly' ? '只读' : '禁用'
                            )
                          )
                        )
                      )
                    )
                  )
                )
              ),

              // Right column: Bottom-Center Approval Popup + Per-Harness Self-Protection
              h(
                'div',
                { className: 'dwu-col' },
                h(
                  'div',
                  { className: 'dwu-card' },
                  h(
                    'div',
                    { className: 'dwu-card-head' },
                    h(
                      'div',
                      null,
                      h('h2', null, '屏幕底部置顶审批浮卡'),
                      h('p', { className: 'dwu-muted' }, '不抢焦点 · 按快捷键放行无需动鼠标（需在宿主侧放行本 MCP）')
                    ),
                    h(
                      'div',
                      { style: { display: 'flex', alignItems: 'center', gap: '8px', flexShrink: 0 } },
                      h(
                        'button',
                        {
                          className: `dwu-chip-btn ${soundOn ? 'is-active' : ''}`,
                          onClick: () =>
                            postAndUpdate(
                              'approval',
                              { sound_enabled: !soundOn },
                              !soundOn ? '已开启弹窗提示音' : '已静音弹窗提示音'
                            ),
                        },
                        soundOn ? '提示音：开' : '提示音：关'
                      ),
                      h(
                        'button',
                        {
                          className: 'dwu-link',
                          onClick: () => {
                            flash('已在屏幕底部弹出预览卡片');
                            postAndUpdate('preview-approval', {});
                          },
                        },
                        '预览浮卡'
                      )
                    )
                  ),
                  h(
                    'div',
                    { className: 'dwu-seg3', style: { width: '100%', display: 'grid', gridTemplateColumns: 'repeat(3,1fr)' } },
                    [
                      ['auto', '全自动'],
                      ['confirm_actions', '动作确认'],
                      ['strict', '严格确认'],
                    ].map(([m, lbl]) =>
                      h(
                        'button',
                        {
                          key: m,
                          className: appr.mode === m ? 'is-acc' : '',
                          onClick: () => postAndUpdate('approval', { mode: m }, `审批模式已切换为「${lbl}」`),
                        },
                        lbl
                      )
                    )
                  ),
                  appr.snooze_remaining_sec > 0 && appr.mode !== 'auto'
                    ? h(
                        'div',
                        { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between' } },
                        h('span', { className: 'dwu-pill warn' }, `免确认中 ${fmtTimer(appr.snooze_remaining_sec)}`),
                        h('button', { className: 'dwu-link', onClick: () => postAndUpdate('approval', { clear_snooze: true }, '已恢复底部确认') }, '立即恢复确认')
                      )
                    : null,
                  h(
                    'div',
                    { className: 'dwu-hk-box' },
                    h(
                      'div',
                      { className: 'dwu-hk-head' },
                      h('span', { className: 'dwu-muted', style: { fontWeight: 600 } }, '放行快捷键（全局拦截，不漏给目标窗口）'),
                      h(
                        'div',
                        { className: 'dwu-chips' },
                        HK_PRESETS.map((p) => {
                          const active =
                            allowKey.toLowerCase() === p.allow_key.toLowerCase() &&
                            snoozeKey.toLowerCase() === p.snooze_key.toLowerCase() &&
                            denyKey.toLowerCase() === p.deny_key.toLowerCase();
                          return h(
                            'button',
                            {
                              key: p.id,
                              className: `dwu-chip-btn ${active ? 'is-active' : ''}`,
                              onClick: () =>
                                postAndUpdate(
                                  'approval',
                                  { allow_key: p.allow_key, snooze_key: p.snooze_key, deny_key: p.deny_key },
                                  `快捷键已切为 ${p.label}`
                                ),
                            },
                            p.label
                          );
                        })
                      )
                    ),
                    h(
                      'div',
                      { className: 'dwu-hk-grid' },
                      [
                        ['allow_key', '允许放行', allowKey],
                        ['snooze_key', '5 分免确认', snoozeKey],
                        ['deny_key', '拒绝操作', denyKey],
                      ].map(([field, lbl, curVal]) =>
                        h(
                          'div',
                          { key: field, className: 'dwu-hk-cell' },
                          h('label', null, lbl),
                          h(
                            'select',
                            {
                              className: 'dwu-select',
                              value: curVal,
                              onChange: (e) => {
                                const nextVal = e.target.value;
                                postAndUpdate('approval', { [field]: nextVal }, `${lbl}按键已设为 ${nextVal}`);
                              },
                            },
                            ensureOpt(curVal).map((opt) => h('option', { key: opt, value: opt }, opt))
                          )
                        )
                      )
                    )
                  )
                ),

                h(
                  'div',
                  { className: 'dwu-card' },
                  h(
                    'div',
                    { className: 'dwu-card-head' },
                    h(
                      'div',
                      null,
                      h('h2', null, '自身 Harness 保护开关'),
                      h('p', { className: 'dwu-muted' }, '控制小深能否操作 DSH / Antigravity / AstrBot 窗口')
                    ),
                    h(
                      'button',
                      {
                        className: 'dwu-link',
                        onClick: () =>
                          postAndUpdate(
                            'harness',
                            { target: '__master__', blocked: !(dash?.self_harness_guard?.block_self_harnesses ?? true) },
                            '总保护开关已更新'
                          ),
                      },
                      dash?.self_harness_guard?.block_self_harnesses ? '总保护：开' : '总保护：关'
                    )
                  ),
                  h(
                    'div',
                    { className: 'dwu-ws-list' },
                    ...(dash?.self_harness_guard?.targets || []).map((t) => {
                      const isExp = !!expanded[t.key];
                      const isAllowed = !t.currently_blocked;
                      const pillCls = !isAllowed ? 'ok' : t.temp_remaining_sec > 0 ? 'warn' : 'err';
                      const pillTxt = !isAllowed ? '已锁定' : t.temp_remaining_sec > 0 ? `临时 ${fmtTimer(t.temp_remaining_sec)}` : '已放行';
                      return h(
                        'div',
                        { key: t.key, className: `dwu-h-item ${isAllowed ? 'is-open' : ''}` },
                        h(
                          'div',
                          {
                            className: 'dwu-h-head',
                            onClick: () => setExpanded((prev) => ({ ...prev, [t.key]: !prev[t.key] })),
                          },
                          h(
                            'div',
                            { style: { display: 'flex', alignItems: 'center', gap: 8 } },
                            h('span', { className: 'dwu-ws-name' }, t.label),
                            t.is_current_host ? h('span', { className: 'dwu-pill acc' }, '当前宿主') : null
                          ),
                          h('span', { className: `dwu-pill ${pillCls}` }, pillTxt)
                        ),
                        h(
                          'div',
                          { className: `dwu-drawer ${isExp ? 'is-exp' : ''}` },
                          h(
                            'div',
                            { className: 'dwu-drawer-in' },
                            h(
                              'div',
                              { className: 'dwu-drawer-body' },
                              h(
                                'div',
                                { className: 'dwu-chips' },
                                h('button', { className: `dwu-chip-btn ${!isAllowed ? 'is-active' : ''}`, onClick: () => postAndUpdate('harness', { target: t.key, blocked: true }, '已锁定保护') }, '锁定保护'),
                                [5, 15, 30].map((min) =>
                                  h('button', { key: min, className: 'dwu-chip-btn', onClick: () => postAndUpdate('harness', { target: t.key, blocked: true, temp_minutes: min }, `临时放行 ${min} 分钟，到期自动回锁`) }, `放行 ${min} 分钟`)
                                ),
                                h('button', { className: 'dwu-chip-btn', onClick: () => postAndUpdate('harness', { target: t.key, blocked: false }, '已长期放行') }, '长期放行')
                              ),
                              h(
                                'div',
                                { style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center' } },
                                h('span', { className: 'dwu-muted' }, `进程：${(t.processes || []).join(', ') || '仅关键词'}`),
                                h('button', { className: 'dwu-link err', onClick: () => postAndUpdate('remove-harness', { target: t.key }, '已移除条目') }, '移除')
                              )
                            )
                          )
                        )
                      );
                    })
                  ),
                  h(
                    'button',
                    {
                      className: 'dwu-ghost-add',
                      onClick: () => {
                        const next = !addOpen;
                        setAddOpen(next);
                        if (next) loadRunningApps();
                      },
                    },
                    addOpen ? '收起添加面板' : '+ 添加 Harness（支持从当前窗口一键点选）'
                  ),
                  h(
                    'div',
                    { className: `dwu-drawer ${addOpen ? 'is-exp' : ''}` },
                    h(
                      'div',
                      { className: 'dwu-drawer-in' },
                      h(
                        'div',
                        { className: 'dwu-drawer-body' },
                        h(
                          'div',
                          { className: 'dwu-chips' },
                          runningApps.length
                            ? runningApps.map((a) =>
                                h(
                                  'button',
                                  {
                                    key: a.process_name,
                                    className: 'dwu-chip-btn',
                                    disabled: a.already_guarded,
                                    onClick: async () => {
                                      await postAndUpdate('add-harness', { label: a.label, process_name: a.process_name, keyword: a.label.toLowerCase(), blocked: true }, `已添加 ${a.label}`);
                                      loadRunningApps();
                                    },
                                  },
                                  `+ ${a.label}${a.already_guarded ? ' · 已保护' : ''}`
                                )
                              )
                            : h('span', { className: 'dwu-muted' }, '未检测到其他桌面窗口')
                        ),
                        h(
                          'form',
                          {
                            className: 'dwu-form-row',
                            onSubmit: async (e) => {
                              e.preventDefault();
                              if (!newLabel.trim()) return;
                              await postAndUpdate('add-harness', { label: newLabel.trim(), process_name: newProc.trim(), keyword: newKw.trim(), blocked: true }, `已添加 ${newLabel.trim()}`);
                              setNewLabel(''); setNewProc(''); setNewKw('');
                              loadRunningApps();
                            },
                          },
                          h('input', { className: 'dwu-input', placeholder: '名称（如 Cursor）', value: newLabel, onChange: (e) => setNewLabel(e.target.value) }),
                          h('input', { className: 'dwu-input', placeholder: '进程名（如 Cursor.exe）', value: newProc, onChange: (e) => setNewProc(e.target.value) }),
                          h('input', { className: 'dwu-input', placeholder: '标题关键词（可选）', value: newKw, onChange: (e) => setNewKw(e.target.value) }),
                          h('button', { type: 'submit', className: 'dwu-btn-pri' }, '添加')
                        )
                      )
                    )
                  )
                )
              )
            ),

          // TAB 2: Perception Engine & Frame Diff Tuning
          tab === 'telemetry' &&
            h(
              'div',
              { className: 'dwu-col' },
              h(
                'div',
                { className: 'dwu-card' },
                h('div', { className: 'dwu-card-head' }, h('div', null, h('h2', null, 'Layer 2 本地 OCR 引擎'), h('p', { className: 'dwu-muted' }, '推荐 Auto：自动首选 Windows 原生 WinRT OCR（~0.2s），不可用时优雅降级 RapidOCR'))),
                h(
                  'div',
                  { className: 'dwu-chips' },
                  [
                    ['auto', 'Auto（推荐 · WinRT 优先）'],
                    ['winrt', '仅 Windows 原生 WinRT (~0.2s)'],
                    ['rapidocr', '仅 RapidOCR (CPU ONNX)'],
                    ['disabled', '关闭 Layer 2（纯两层模式）'],
                  ].map(([eng, lbl]) =>
                    h(
                      'button',
                      {
                        key: eng,
                        className: `dwu-chip-btn ${dash?.settings?.ocr_engine === eng ? 'is-active' : ''}`,
                        onClick: () => postAndUpdate('settings', { ocr_engine: eng }, `OCR 引擎已切换为 ${eng}`),
                      },
                      lbl
                    )
                  )
                )
              ),
              h(
                'div',
                { className: 'dwu-card' },
                h(
                  'div',
                  { className: 'dwu-card-head' },
                  h('div', null, h('h2', null, '本地 0-Token 帧差灵敏度'), h('p', { className: 'dwu-muted' }, '点击/输入后本地对比缩略图像素变化，完全不发图片给模型')),
                  h('span', { className: 'dwu-pill acc' }, `${Number(dash?.settings?.change_threshold_pct ?? 0.05).toFixed(2)}%`)
                ),
                h('input', {
                  type: 'range',
                  min: 0.02,
                  max: 1.0,
                  step: 0.01,
                  value: dash?.settings?.change_threshold_pct ?? 0.05,
                  onChange: (e) => postAndUpdate('settings', { change_threshold_pct: Number(e.target.value) }),
                })
              )
            ),

          // TAB 3: Live Redacted Audit Feed
          tab === 'audit' &&
            h(
              'div',
              { className: 'dwu-card' },
              h('div', { className: 'dwu-card-head' }, h('div', null, h('h2', null, '实时脱敏操作流'), h('p', { className: 'dwu-muted' }, '所有输入文本均已脱敏为 [REDACTED]，每 2.5 秒静默刷新'))),
              h(
                'div',
                { className: 'dwu-ws-list' },
                (dash?.recent_audit || []).length
                  ? (dash?.recent_audit || []).map((e, i) => {
                      const st = e.status || 'ok';
                      const cls = st === 'ok' ? 'ok' : st === 'blocked' || st === 'denied' || st === 'killswitch' ? 'warn' : 'err';
                      return h(
                        'div',
                        { key: i, className: 'dwu-audit-row' },
                        h(
                          'div',
                          { className: 'dwu-audit-top' },
                          h('span', { className: `dwu-pill ${cls}` }, st.toUpperCase()),
                          h('span', { className: 'dwu-mono' }, e.tool || ''),
                          h('span', { className: 'dwu-muted' }, e.duration_ms != null ? `${Math.round(e.duration_ms)}ms` : ''),
                          h('span', { className: 'dwu-muted', style: { marginLeft: 'auto' } }, (e.ts || '').slice(11, 19))
                        ),
                        h('div', { className: 'dwu-muted' }, e.target?.process ? `${e.target.process} · ${e.target.title || ''}` : e.summary || '-')
                      );
                    })
                  : h('div', { className: 'dwu-muted' }, '暂无操作记录')
              )
            ),

          // TAB 4: Blacklist Editor + One-Click Marketplace Health Check
          tab === 'health' &&
            h(
              'div',
              { className: 'dwu-grid-2' },
              h(
                'div',
                { className: 'dwu-col' },
                h(
                  'div',
                  { className: 'dwu-card' },
                  h(
                    'div',
                    { className: 'dwu-card-head' },
                    h('div', null, h('h2', null, '一键环境体检（市场用户向导）'), h('p', { className: 'dwu-muted' }, '检测 Python 核心、UIA、原生 WinRT OCR 与 DSH MCP 挂载状态')),
                    h('button', { className: 'dwu-btn-pri', onClick: runDiag }, '重新体检')
                  ),
                  h(
                    'div',
                    { className: 'dwu-ws-list' },
                    (diag?.checks || []).map((c) =>
                      h(
                        'div',
                        { key: c.id, className: 'dwu-check-row' },
                        h('div', null, h('div', { className: 'dwu-ws-name' }, c.label), h('div', { className: 'dwu-muted' }, c.detail)),
                        h('span', { className: `dwu-pill ${c.ok ? 'ok' : 'warn'}` }, c.ok ? '正常' : '待处理')
                      )
                    )
                  )
                )
              ),
              h(
                'div',
                { className: 'dwu-col' },
                h(
                  'div',
                  { className: 'dwu-card' },
                  h('h2', { style: { margin: 0, fontSize: 14 } }, '核心敏感进程黑名单（始终拦截）'),
                  h(
                    'div',
                    { className: 'dwu-chips' },
                    (dash?.blacklist?.processes || []).map((p) =>
                      h('button', { key: p, className: 'dwu-chip-btn', title: '点击移除', onClick: () => postAndUpdate('settings', { remove_process: p }, `已移除 ${p}`) }, `${p} ×`)
                    )
                  ),
                  h(
                    'form',
                    {
                      className: 'dwu-form-row',
                      onSubmit: (e) => {
                        e.preventDefault();
                        if (!addProcText.trim()) return;
                        postAndUpdate('settings', { add_process: addProcText.trim() }, `已添加拦截进程 ${addProcText.trim()}`);
                        setAddProcText('');
                      },
                    },
                    h('input', { className: 'dwu-input', placeholder: '添加敏感进程，如 keepass.exe', value: addProcText, onChange: (e) => setAddProcText(e.target.value) }),
                    h('button', { type: 'submit', className: 'dwu-btn-pri' }, '添加')
                  )
                ),
                h(
                  'div',
                  { className: 'dwu-card' },
                  h('h2', { style: { margin: 0, fontSize: 14 } }, '核心敏感标题关键词（始终拦截）'),
                  h(
                    'div',
                    { className: 'dwu-chips' },
                    (dash?.blacklist?.keywords || []).map((k) =>
                      h('button', { key: k, className: 'dwu-chip-btn', title: '点击移除', onClick: () => postAndUpdate('settings', { remove_keyword: k }, `已移除 ${k}`) }, `${k} ×`)
                    )
                  ),
                  h(
                    'form',
                    {
                      className: 'dwu-form-row',
                      onSubmit: (e) => {
                        e.preventDefault();
                        if (!addKwText.trim()) return;
                        postAndUpdate('settings', { add_keyword: addKwText.trim() }, `已添加敏感关键词 ${addKwText.trim()}`);
                        setAddKwText('');
                      },
                    },
                    h('input', { className: 'dwu-input', placeholder: '添加标题关键词，如 网银 / 密码', value: addKwText, onChange: (e) => setAddKwText(e.target.value) }),
                    h('button', { type: 'submit', className: 'dwu-btn-pri' }, '添加')
                  )
                )
              )
            )
        ),
        h('div', { className: `dwu-toast ${toast ? 'is-show' : ''}` }, toast)
      );
    }

    const name = 'dsh-win-uia';
    const inject = ['slots', 'locale'];

    function apply(ctx) {
      ctx.effect(() => ctx.locale.register(NS, LOCALES), 'dsh-win-uia: locales');
      ctx.effect(() => installStyles(), 'dsh-win-uia: styles');
      const t = ctx.locale.bind(NS);

      // Register native left-sidebar entry + full-canvas main panel
      ctx.slots.inject('sidebar.panellist', () => {
        const offMain = ctx.slots.register(
          { name: 'main', key: PANEL_ID, locale: NS },
          WinUiaMainPanel
        );
        const offRow = ctx.slots.register(
          {
            name: 'sidebar.panellist',
            id: PANEL_ID,
            order: 22,
            label: () => t('nav'),
            locale: NS,
          },
          SidebarIcon
        );
        return () => {
          if (typeof offRow === 'function') offRow();
          if (typeof offMain === 'function') offMain();
        };
      });

      // Also expose inside Settings for discoverability & older DSH versions
      ctx.slots.inject('settings.section', () =>
        ctx.slots.register(
          {
            name: 'settings.section',
            id: 'win-uia',
            order: 35,
            label: () => t('settingsTab'),
            locale: NS,
          },
          WinUiaMainPanel
        )
      );
    }

    exports.name = name;
    exports.inject = inject;
    exports.apply = apply;
    return module.exports;
  },
});
