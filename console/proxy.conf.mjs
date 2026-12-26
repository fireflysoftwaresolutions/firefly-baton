// The dev server sends API, sign-in and stream calls to a local baton server (uv run baton-server).
// BATON_SERVER overrides the address.
const target = process.env.BATON_SERVER ?? 'http://127.0.0.1:8000';

export default [
  {
    context: ['/v1', '/auth'],
    target,
    changeOrigin: false,
    ws: false,
  },
];
