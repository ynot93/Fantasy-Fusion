/** @type {import('tailwindcss').Config} */
export default {
  content: [
    './index.html',
    './index.tsx',
    './App.tsx',
    './components/**/*.{ts,tsx}',
    './pages/**/*.{ts,tsx}',
    './context/**/*.{ts,tsx}',
  ],
  theme: {
    extend: {
      colors: {
        'brand-dark': '#0D1117',
        'brand-secondary': '#161B22',
        'brand-border': '#30363D',
        'brand-primary-accent': '#58A6FF',
        'brand-secondary-accent': '#F778BA',
      },
    },
  },
  plugins: [],
};
