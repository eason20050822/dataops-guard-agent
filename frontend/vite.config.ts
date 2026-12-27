import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  base: './',
  plugins: [react()],
  server: { strictPort: true },
  preview: { strictPort: true },
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: 'react',
              test: /node_modules[\\/](?:react|react-dom|scheduler)[\\/]/,
              priority: 3,
            },
            {
              name: 'charts',
              test: /node_modules[\\/]recharts[\\/]/,
              priority: 2,
              includeDependenciesRecursively: false,
            },
            {
              name: 'chart-utils',
              test: /node_modules[\\/](?:d3-|victory-|react-redux|redux|@reduxjs|immer|reselect|decimal.js|es-toolkit)/,
              priority: 1,
            },
          ],
        },
      },
    },
  },
})
