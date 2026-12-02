/** Colours come from CSS variables so one palette serves light and dark mode. */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        bg: 'var(--bg)', card: 'var(--card)', ink: 'var(--ink)', mute: 'var(--mute)',
        line: 'var(--line)', acc: 'var(--acc)', ok: 'var(--ok)', bad: 'var(--bad)',
      },
      fontFamily: {
        serif: ['Georgia', '"Iowan Old Style"', 'serif'],
        mono: ['ui-monospace', '"SF Mono"', 'Menlo', 'Consolas', 'monospace'],
      },
    },
  },
  plugins: [],
}
