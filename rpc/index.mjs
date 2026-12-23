// The RPC contract shared by the server and TUI parts (`Rpc.define` is the identity).
export const FlowProgress = {
  id: 'deskil.progress',
  methods: {
    progress: {
      input: {
        type: 'object',
        properties: {
          sessionIDs: { type: 'array', items: { type: 'string' } },
        },
        required: ['sessionIDs'],
        additionalProperties: false,
      },
      output: {
        type: 'object',
        properties: {
          schema: { type: 'number' },
          runs: { type: 'array', items: { type: 'object' } },
        },
        required: ['schema', 'runs'],
        additionalProperties: false,
      },
    },
  },
  events: {},
};
