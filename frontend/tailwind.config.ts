import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          "-apple-system",
          "BlinkMacSystemFont",
          '"SF Pro Text"',
          "var(--font-sans)",
          '"Inter"',
          '"Segoe UI"',
          "sans-serif",
        ],
        display: [
          "-apple-system",
          '"SF Pro Display"',
          "var(--font-sans)",
          '"Inter"',
          "sans-serif",
        ],
        mono: [
          "ui-monospace",
          '"SF Mono"',
          "var(--font-mono)",
          "Menlo",
          "monospace",
        ],
      },
      colors: {
        canvas: "#fbfbfd",
        surface: "#ffffff",
        hairline: "#e8e8ed",
        accent: "#0071e3",
        ink: {
          DEFAULT: "#1d1d1f",
          muted: "#86868b",
        },
        status: {
          pass: "#1f8a3b",
          "pass-bg": "#e8f6ec",
          fail: "#d70015",
          "fail-bg": "#fdecee",
          running: "#b25e00",
          "running-bg": "#fff3e0",
        },
      },
      borderRadius: {
        card: "18px",
        stats: "14px",
        drawer: "24px",
      },
      boxShadow: {
        card: "0 1px 2px rgba(0, 0, 0, .04), 0 8px 30px rgba(0, 0, 0, .04)",
        seg: "0 1px 3px rgba(0, 0, 0, .14)",
        drawer: "-24px 0 60px rgba(20, 24, 40, .14)",
      },
    },
  },
  plugins: [],
};

export default config;
