<template>
  <el-dialog
    :model-value="modelValue"
    width="820px"
    top="6vh"
    class="preview-dialog"
    :close-on-click-modal="false"
    @update:model-value="(v) => emit('update:modelValue', v)"
    @open="handleOpen"
  >
    <template #header>
      <div class="dlg-head">
        <span class="ext-badge" :class="`ext-${doc?.file_type}`">
          {{ (doc?.file_type || '').toUpperCase() }}
        </span>
        <span class="dlg-title" :title="doc?.filename">{{ doc?.filename || '文档预览' }}</span>
      </div>
    </template>

    <div v-loading="loading" class="preview-body">
      <el-alert
        v-if="error"
        class="load-error"
        :title="error"
        type="error"
        :closable="false"
        show-icon
      />
      <el-tabs v-else v-model="activeTab">
        <!-- 解析后的纯文本（AI 实际"读"到的内容） -->
        <el-tab-pane label="解析文本" name="text">
          <pre v-if="content" class="plain-text">{{ content }}</pre>
          <el-empty v-else description="暂无解析内容" :image-size="80" />
        </el-tab-pane>

        <!-- 切块结果（检索的最小单位） -->
        <el-tab-pane :label="`切片 (${chunks.length})`" name="chunks">
          <div v-if="chunks.length" class="chunk-list">
            <div v-for="(chunk, i) in chunks" :key="i" class="chunk">
              <div class="chunk-head">
                <span class="chunk-no">#{{ i + 1 }}</span>
                <span class="chunk-len">{{ chunk.length }} 字</span>
              </div>
              <div class="chunk-body">{{ chunk }}</div>
            </div>
          </div>
          <el-empty v-else description="暂无切片数据" :image-size="80" />
        </el-tab-pane>

        <!-- 原文：PDF / 文本类由浏览器原生渲染，Word 无法直接渲染 -->
        <el-tab-pane label="原文" name="raw">
          <iframe v-if="renderable" class="raw-frame" :src="rawUrl" />
          <div v-else class="raw-tip">
            <el-icon :size="26"><Document /></el-icon>
            <p>浏览器无法直接预览 Word 文档，点击右下角「下载原文」在本地查看</p>
          </div>
        </el-tab-pane>
      </el-tabs>
    </div>

    <template #footer>
      <a :href="rawUrl" target="_blank" rel="noopener" class="download-link">
        <el-button :icon="Download">下载原文</el-button>
      </a>
      <el-button type="primary" @click="emit('update:modelValue', false)">关闭</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'
import { Document, Download } from '@element-plus/icons-vue'
import { getDocumentContent } from '../../api/knowledge'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  doc: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])

const activeTab = ref('text')
const loading = ref(false)
const error = ref('')
const content = ref('')
const chunks = ref([])

const rawUrl = computed(() => props.doc?.url || '')
// PDF 与纯文本类浏览器可原生渲染；docx 交给下载
const renderable = computed(() => ['pdf', 'txt', 'md', 'markdown'].includes(props.doc?.file_type))

async function handleOpen() {
  activeTab.value = 'text'
  error.value = ''
  content.value = ''
  chunks.value = []
  if (!props.doc?.id) return

  loading.value = true
  try {
    const res = await getDocumentContent(props.doc.id)
    content.value = res.content || ''
    chunks.value = res.chunks || []
  } catch (e) {
    // 在弹窗内部也给出明确提示，避免用户看到空内容不知道原因
    error.value = e?.response?.data?.detail || '加载预览失败，请检查后端服务或刷新重试'
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.dlg-head {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  padding-right: 30px;
}

.ext-badge {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 700;
  padding: 3px 8px;
  border-radius: 6px;
  color: #5b7cfa;
  background: #edf1ff;
}

.ext-pdf {
  color: #f56c6c;
  background: #fdeeee;
}

.ext-docx {
  color: #409eff;
  background: #eaf4ff;
}

.ext-md,
.ext-markdown {
  color: #67c23a;
  background: #eefaf0;
}

.ext-txt {
  color: #8a94a8;
  background: #f1f3f7;
}

.dlg-title {
  font-size: 15px;
  font-weight: 600;
  color: #2b3a55;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-body {
  min-height: 320px;
}

.preview-body :deep(.el-tabs__content) {
  overflow: visible;
}

.plain-text {
  margin: 0;
  max-height: 56vh;
  overflow: auto;
  padding: 14px 16px;
  border-radius: 10px;
  background: #f8fafd;
  border: 1px solid #eef1f8;
  font-size: 13px;
  line-height: 1.75;
  color: #3d4a60;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: 'Consolas', 'Microsoft YaHei', monospace;
}

.chunk-list {
  max-height: 56vh;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.chunk {
  border: 1px solid #eef1f8;
  border-radius: 10px;
  padding: 10px 12px;
  background: #fbfcff;
  transition: border-color 0.2s, box-shadow 0.2s;
}

.chunk:hover {
  border-color: #c9d4ff;
  box-shadow: 0 6px 18px rgba(91, 124, 250, 0.08);
}

.chunk-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 6px;
}

.chunk-no {
  font-size: 12px;
  font-weight: 700;
  color: #5b7cfa;
  background: #edf1ff;
  padding: 1px 8px;
  border-radius: 20px;
}

.chunk-len {
  font-size: 12px;
  color: #8a94a8;
}

.chunk-body {
  font-size: 13px;
  line-height: 1.7;
  color: #4a566b;
  word-break: break-word;
}

.raw-frame {
  width: 100%;
  height: 56vh;
  border: 1px solid #eef1f8;
  border-radius: 10px;
  background: #fff;
}

.raw-tip {
  height: 260px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: var(--text-sub, #8a94a8);
  font-size: 13px;
}

.download-link {
  margin-right: 10px;
  text-decoration: none;
}

.load-error {
  margin-bottom: 12px;
}
</style>
