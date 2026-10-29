<template>
  <div class="panel search-panel">
    <div class="panel-head">
      <h3>检索测试</h3>
      <p>输入问题，实时查看知识库命中的片段与相似度，用于验证索引质量</p>
    </div>

    <div class="search-bar">
      <el-input
        v-model="query"
        placeholder="例如：红烧肉的做法有哪些关键步骤？"
        clearable
        @keyup.enter="run"
      />
      <el-button type="primary" :icon="Search" :loading="loading" @click="run">检索</el-button>
    </div>

    <div v-if="searched" class="result">
      <div v-if="!items.length" class="empty">
        <el-icon :size="18"><WarnTriangleFilled /></el-icon>
        <span>未命中任何知识片段，请先上传相关文档或换个说法重试</span>
      </div>
      <div v-for="(item, i) in items" :key="i" class="hit">
        <div class="hit-head">
          <span class="file">{{ item.filename }}</span>
          <el-progress
            class="bar"
            :percentage="scorePercent(item.score)"
            :stroke-width="8"
            :show-text="false"
            :color="scoreColor(item.score)"
          />
          <span class="score">{{ scorePercent(item.score) }}%</span>
        </div>
        <div class="hit-body">{{ item.content }}</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { Search, WarnTriangleFilled } from '@element-plus/icons-vue'
import { searchKnowledge } from '../../api/knowledge'

const query = ref('')
const loading = ref(false)
const searched = ref(false)
const items = ref([])

function scorePercent(score) {
  return Math.max(0, Math.min(100, Math.round((score || 0) * 100)))
}

function scoreColor(score) {
  const p = scorePercent(score)
  if (p >= 70) return '#67c23a'
  if (p >= 40) return '#e6a23c'
  return '#f56c6c'
}

async function run() {
  const text = query.value.trim()
  if (!text || loading.value) return
  loading.value = true
  try {
    const res = await searchKnowledge(text)
    items.value = res.items || []
    searched.value = true
  } catch {
    /* 错误提示由 axios 拦截器统一处理 */
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.search-panel {
  margin-top: 18px;
}

.panel-head h3 {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-main);
}

.panel-head p {
  margin-top: 4px;
  font-size: 13px;
  color: var(--text-sub);
}

.search-bar {
  display: flex;
  gap: 10px;
  margin-top: 14px;
}

.result {
  margin-top: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.empty {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 16px;
  border-radius: 10px;
  background: #fff7e6;
  color: #b8860b;
  font-size: 13px;
}

.hit {
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px 14px;
  background: #fbfcff;
  transition: box-shadow 0.2s, border-color 0.2s;
}

.hit:hover {
  border-color: #c9d4ff;
  box-shadow: 0 6px 18px rgba(91, 124, 250, 0.1);
}

.hit-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
}

.file {
  font-size: 13px;
  font-weight: 600;
  color: var(--brand-dark);
  background: var(--brand-light);
  padding: 2px 10px;
  border-radius: 20px;
}

.bar {
  flex: 1;
  max-width: 220px;
}

.score {
  font-size: 12px;
  color: var(--text-sub);
  width: 46px;
  text-align: right;
}

.hit-body {
  font-size: 13px;
  line-height: 1.7;
  color: #4a566b;
  word-break: break-word;
}
</style>
