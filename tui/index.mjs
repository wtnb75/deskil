import { FlowProgress } from '../rpc/index.mjs';

const PANEL_NAME = 'deskil.panel';

let jsx = null;
let jsxLoaded = false;

async function loadJsx() {
  if (jsxLoaded) return;
  jsxLoaded = true;
  try {
    const runtime = await import('@opentui/solid/jsx-runtime');
    if (typeof runtime.jsx === 'function') jsx = runtime.jsx;
  } catch {
    jsx = null;
  }
}

function flowLabel(run) {
  const name =
    typeof run.name === 'string' && run.name ? run.name : run.run_id ?? 'flow';
  const current = typeof run.current === 'string' ? run.current : '?';
  const status = typeof run.status === 'string' ? run.status : '';
  return status ? `${name}  ${current} (${status})` : `${name}  ${current}`;
}

function panelLine(run) {
  const id = typeof run.run_id === 'string' ? run.run_id : '';
  return id ? `${flowLabel(run)}  ${id}` : flowLabel(run);
}

function render(lines) {
  if (typeof jsx !== 'function') return lines.join('\n');
  try {
    return jsx('box', {
      flexDirection: 'column',
      children: lines.map((line) => jsx('text', { children: line })),
    });
  } catch {
    return lines.join('\n');
  }
}

function linesFor(state, detailed) {
  const lines = ['Flow runs'];
  if (state.error) lines.push(`error: ${state.error}`);
  const runs = Array.isArray(state.runs) ? state.runs : [];
  if (runs.length === 0) lines.push('no runs');
  else {
    for (const run of runs) {
      lines.push(detailed ? panelLine(run) : flowLabel(run));
    }
  }
  return lines;
}

export default {
  id: 'deskil.tui',
  async setup(context) {
    await loadJsx();
    const store = context.storage?.memory?.('deskil.runs', {
      initial: { runs: [], error: '' },
    });
    const state = store ? store[0] : { runs: [], error: '' };
    const update = store ? store[1] : (mutate) => mutate(state);
    let current = '';
    let lastKey = '';
    let lastAt = 0;
    let inFlight = false;

    const sessionIDs = (sessionID) => {
      const ids = [sessionID];
      try {
        const family = context.data?.session?.family?.(sessionID);
        if (Array.isArray(family)) {
          for (const id of family) {
            if (typeof id === 'string' && id && !ids.includes(id)) ids.push(id);
          }
        }
      } catch {
        // the family is optional: show the current session's runs alone
      }
      return ids;
    };

    const refresh = async (sessionID, force = false) => {
      if (!sessionID || typeof sessionID !== 'string') return;
      if (!context.client?.rpc) return;
      if (inFlight) return;
      const ids = sessionIDs(sessionID);
      const key = ids.join(',');
      if (!force && key === lastKey && Date.now() - lastAt < 5000) return;
      lastKey = key;
      lastAt = Date.now();
      inFlight = true;
      try {
        const api = context.client.rpc(FlowProgress);
        const result = await api.progress({ sessionIDs: ids });
        const runs = Array.isArray(result?.runs) ? result.runs : [];
        update((draft) => {
          draft.runs = runs;
          draft.error = '';
        });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        update((draft) => {
          draft.error = message;
        });
      } finally {
        inFlight = false;
      }
    };

    const sidebarRender = (input) => {
      const sessionID = typeof input?.sessionID === 'string' ? input.sessionID : '';
      if (sessionID) current = sessionID;
      void refresh(sessionID);
      return render(linesFor(state, false));
    };

    const panelRender = (panel) => {
      if (!panel || panel.name !== PANEL_NAME) return null;
      const sessionID = typeof panel.sessionID === 'string' ? panel.sessionID : '';
      if (sessionID) current = sessionID;
      void refresh(sessionID);
      return render(linesFor(state, true));
    };

    const disposers = [
      context.ui.slot({ append: 'sidebar.content', render: sidebarRender }),
      context.ui.slot({ append: 'session.panel', render: panelRender }),
    ];
    context.keymap.layer(() => ({
      mode: 'global',
      commands: [
        {
          id: 'deskil.panel.open',
          title: 'Open deskil panel',
          slash: { name: 'deskil-panel' },
          run: () => {
            context.ui.panel.open(PANEL_NAME);
          },
        },
      ],
    }));

    const timer = setInterval(() => {
      if (current) void refresh(current, true);
    }, 5000);
    timer.unref?.();
    return () => {
      clearInterval(timer);
      for (const dispose of disposers) {
        if (typeof dispose === 'function') dispose();
      }
    };
  },
};
