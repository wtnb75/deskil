/** @jsxImportSource @opentui/solid */
import { FlowProgress } from '../rpc/index.mjs';
import { paneRows, UNREADABLE } from '../shared/panel/model';
import type { Row, RowTone, Snapshot } from '../shared/panel/model';

const PANEL_NAME = 'deskil.panel';

type State = {
  runs: any[];
  error: string;
  now: number;
};

function themeColor(value: any): string | undefined {
  if (typeof value === 'string') return value;
  if (value && typeof value === 'object' && typeof value.base === 'string') {
    return value.base;
  }
  return undefined;
}

function toneColor(tone: RowTone, theme: any): string {
  const text = theme?.text ?? {};
  const feedback = text.feedback ?? {};
  const base = themeColor(text.base) ?? text.base;
  switch (tone) {
    case 'current':
      return themeColor(text.accent) ?? themeColor(feedback.info) ?? base;
    case 'gate':
      return themeColor(feedback.warning) ?? themeColor(feedback.error) ?? base;
    case 'done':
      return themeColor(feedback.success) ?? base;
    case 'skipped':
    case 'note':
      return themeColor(text.muted) ?? base;
    default:
      return base;
  }
}

export default {
  id: 'deskil.tui',
  async setup(context: any) {
    const store = context.storage?.memory?.('deskil.runs', {
      initial: { runs: [], error: '', now: 0 },
    });
    const state: State = store ? store[0] : { runs: [], error: '', now: 0 };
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
          draft.now = Date.now();
        });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        update((draft) => {
          draft.runs = [];
          draft.error = message;
          draft.now = Date.now();
        });
      } finally {
        inFlight = false;
      }
    };

    const rowsFor = (input: any): Row[] => {
      const height = [input?.bodyRows, input?.height].find(
        (value) => typeof value === 'number' && value > 0,
      );
      const bodyRows =
        typeof height === 'number' ? height : Number.POSITIVE_INFINITY;
      const snapshot: Snapshot = {
        runs: Array.isArray(state.runs) ? state.runs : [],
        error: state.error || null,
      };
      try {
        return paneRows(snapshot, state.now || Date.now(), bodyRows);
      } catch {
        return [{ text: UNREADABLE, tone: 'note', wrap: true }];
      }
    };

    const renderRows = (input: any) => (
      <box flexDirection="column">
        {() =>
          rowsFor(input).map((row) => (
            <text fg={toneColor(row.tone, context.theme)}>{row.text}</text>
          ))
        }
      </box>
    );

    const sidebarRender = (input: any) => {
      const sessionID = typeof input?.sessionID === 'string' ? input.sessionID : '';
      if (sessionID) current = sessionID;
      void refresh(sessionID);
      return renderRows(input);
    };

    const panelRender = (panel: any) => {
      if (!panel || panel.name !== PANEL_NAME) return null;
      const sessionID = typeof panel.sessionID === 'string' ? panel.sessionID : '';
      if (sessionID) current = sessionID;
      void refresh(sessionID);
      return renderRows(panel);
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
