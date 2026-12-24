/** @jsxImportSource @opentui/solid */
import { FlowProgress } from '../rpc/index.mjs';

const PANEL_NAME = 'deskil.panel';

type Run = {
  run_id?: string;
  name?: string;
  current?: string;
  status?: string;
};

type State = {
  runs: Run[];
  error: string;
};

function flowLabel(run: Run): string {
  const name =
    typeof run.name === 'string' && run.name ? run.name : run.run_id ?? 'flow';
  const current = typeof run.current === 'string' ? run.current : '?';
  const status = typeof run.status === 'string' ? run.status : '';
  return status ? `${name}  ${current} (${status})` : `${name}  ${current}`;
}

function panelLine(run: Run): string {
  const id = typeof run.run_id === 'string' ? run.run_id : '';
  return id ? `${flowLabel(run)}  ${id}` : flowLabel(run);
}

function linesFor(state: State, detailed: boolean): string[] {
  const lines = ['Flow runs'];
  if (state.error) lines.push(`error: ${state.error}`);
  const runs = Array.isArray(state.runs) ? state.runs : [];
  if (runs.length === 0) {
    if (!state.error) lines.push('no runs');
  } else {
    for (const run of runs) {
      lines.push(detailed ? panelLine(run) : flowLabel(run));
    }
  }
  return lines;
}

function colorFor(line: string, theme: any): string {
  if (line.startsWith('error:')) return theme.text.feedback.error.base;
  if (line === 'Flow runs' || line === 'no runs') return theme.text.muted;
  return theme.text.base;
}

export default {
  id: 'deskil.tui',
  async setup(context: any) {
    const store = context.storage?.memory?.('deskil.runs', {
      initial: { runs: [], error: '' },
    });
    const state: State = store ? store[0] : { runs: [], error: '' };
    const update = store ? store[1] : (mutate: (draft: State) => void) => mutate(state);
    let current = '';
    let lastKey = '';
    let lastAt = 0;
    let inFlight = false;

    const sessionIDs = (sessionID: string): string[] => {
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

    const sessionLocation = (sessionID: string) => {
      let session: any;
      try {
        session = context.data?.session?.get?.(sessionID);
      } catch {
        session = undefined;
      }
      return session?.location ?? context.location;
    };

    const refresh = async (sessionID: string, force = false) => {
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
        const location = sessionLocation(sessionID);
        const options = location ? { location } : undefined;
        const result = await api.progress({ sessionIDs: ids }, options);
        const runs = Array.isArray(result?.runs) ? result.runs : [];
        update((draft) => {
          draft.runs = runs;
          draft.error = '';
        });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        update((draft) => {
          draft.runs = [];
          draft.error = message;
        });
      } finally {
        inFlight = false;
      }
    };

    const view = (detailed: boolean) => (
      <box flexDirection="column">
        {() =>
          linesFor(state, detailed).map((line) => (
            <text fg={colorFor(line, context.theme)}>{line}</text>
          ))
        }
      </box>
    );

    const sidebarRender = (input: any) => {
      const sessionID = typeof input?.sessionID === 'string' ? input.sessionID : '';
      if (sessionID) current = sessionID;
      void refresh(sessionID);
      return view(false);
    };

    const panelRender = (panel: any) => {
      if (!panel || panel.name !== PANEL_NAME) return null;
      const sessionID = typeof panel.sessionID === 'string' ? panel.sessionID : '';
      if (sessionID) current = sessionID;
      void refresh(sessionID);
      return view(true);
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
