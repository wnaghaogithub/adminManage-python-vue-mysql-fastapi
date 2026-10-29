import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { visualizer } from 'rollup-plugin-visualizer'

export default defineConfig({
  plugins: [
    vue(),
    // 打包体积分析：npm run build 后在项目根目录生成 stats.html，
    // 浏览器直接打开即可看到各模块体积的交互式矩形树图（可点击下钻、按体积排序、搜索定位）。
    // template: treemap（矩形树图）| sunburst（旭日图）| network（网络图），treemap 最常用。
    visualizer({
      filename: 'stats.html',
      template: 'treemap',
      // 只统计源码体积（Gzip 前后对比可自己在图上切换）
      gzipSize: true,
      brotliSize: true,
      // 打包完自动弹出报告页面（依赖系统默认浏览器）
      open: false,
    }),
  ],
  build: {
    // 超过 800KB 的 chunk 会在构建输出里打警告，方便定位超大依赖
    chunkSizeWarningLimit: 800,
    rollupOptions: {
      output: {
        // 手动分包：把体积大的第三方库拆成独立 chunk，避免单个 index.js 巨大
        manualChunks: {
          vue: ['vue', 'vue-router', 'pinia'],
          'element-plus': ['element-plus', '@element-plus/icons-vue'],
          editor: ['@wangeditor/editor', '@wangeditor/editor-for-vue'],
          markdown: ['markdown-it', 'highlight.js'],
        },
      },
    },
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/uploads': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
