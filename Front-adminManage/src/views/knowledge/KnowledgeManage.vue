<template>
  <div class="page">
    <div class="content-inner">
      <!-- 未配置向量化 Key 时的全局提示 -->
      <el-alert
        v-if="!kbStatus.embedding_ready"
        title="知识库向量化未配置"
        type="warning"
        :closable="false"
        show-icon
        class="kb-status-alert"
      >
        <template #default>
          未检测到 <code>DASHSCOPE_API_KEY</code>，文档无法向量化，AI 助手也无法检索知识库。
          请在 <code>Back-adminManage/.env</code> 中配置后重启后端服务。
        </template>
      </el-alert>

      <!-- 顶部操作区 -->
      <div class="panel hero">
        <div class="hero-text">
          <h2>知识库管理</h2>
          <p>上传文档后自动解析、切块并向量化入库，AI 助手回答时会检索并引用这些内容。</p>
        </div>
        <div class="hero-actions">
          <el-upload
            :show-file-list="false"
            :http-request="handleUpload"
            :before-upload="beforeUpload"
            :accept="acceptExt"
          >
            <el-button type="primary" :icon="UploadFilled">上传文档</el-button>
          </el-upload>
          <el-button :icon="RefreshRight" :loading="reindexing" @click="handleReindexAll">
            重建全部索引
          </el-button>
        </div>
      </div>

      <!-- 统计卡片 -->
      <div class="stats">
        <div v-for="s in stats" :key="s.label" class="stat">
          <div class="stat-icon" :style="{ background: s.bg, color: s.color }">
            <el-icon :size="22"><component :is="s.icon" /></el-icon>
          </div>
          <div class="stat-info">
            <span class="stat-value">{{ s.value }}</span>
            <span class="stat-label">{{ s.label }}</span>
          </div>
        </div>
      </div>

      <!-- 上传拖拽区 -->
      <el-upload
        class="drop-zone"
        drag
        multiple
        :show-file-list="false"
        :http-request="handleUpload"
        :before-upload="beforeUpload"
        :accept="acceptExt"
      >
        <div class="drop-inner">
          <el-icon :size="34" class="drop-icon"><UploadFilled /></el-icon>
          <div class="drop-title">将文件拖到此处，或<em>点击上传</em></div>
          <div class="drop-tip">支持 PDF / Word / TXT / Markdown，单文件不超过 20MB</div>
        </div>
      </el-upload>

      <!-- 文档列表 -->
      <div class="panel table-panel">
        <div class="panel-head">
          <h3>已收录文档</h3>
          <span class="panel-sub">状态为「处理中」时系统正在后台解析与向量化，稍后自动刷新</span>
        </div>

        <el-table
          v-loading="loading"
          :data="list"
          stripe
          style="width: 100%"
          :header-cell-style="{ background: '#f7f9fd', color: '#5a6a85', fontWeight: 600 }"
        >
          <el-table-column label="文件名" min-width="240">
            <template #default="{ row }">
              <div class="file-cell">
                <span class="ext-badge" :class="`ext-${row.file_type}`">
                  {{ (row.file_type || '').toUpperCase() }}
                </span>
                <span class="file-name" :title="row.filename">{{ row.filename }}</span>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="大小" width="100" align="center">
            <template #default="{ row }">
              <span class="muted">{{ formatSize(row.size) }}</span>
            </template>
          </el-table-column>

          <el-table-column label="切片数" width="90" align="center">
            <template #default="{ row }">
              <span class="muted">{{ row.chunk_count || '-' }}</span>
            </template>
          </el-table-column>

          <el-table-column label="状态" width="120" align="center">
            <template #default="{ row }">
              <el-tag :type="statusMeta(row.status).type" effect="light" round>
                {{ statusMeta(row.status).label }}
              </el-tag>
            </template>
          </el-table-column>

          <el-table-column label="上传时间" width="170" align="center">
            <template #default="{ row }">
              <span class="muted">{{ formatTime(row.create_time) }}</span>
            </template>
          </el-table-column>

          <el-table-column label="操作" width="230" align="center" fixed="right">
            <template #default="{ row }">
              <el-tooltip v-if="row.status === 'failed'" :content="row.error || '索引失败'" placement="top">
                <el-icon class="warn-icon"><WarningFilled /></el-icon>
              </el-tooltip>
              <el-button link type="primary" :icon="View" @click="handlePreview(row)">预览</el-button>
              <el-button link type="primary" :icon="RefreshRight" @click="handleReindex(row)">重建</el-button>
              <el-button link type="danger" :icon="Delete" @click="handleDelete(row)">删除</el-button>
            </template>
          </el-table-column>

          <template #empty>
            <div class="empty">
              <el-icon :size="30"><FolderOpened /></el-icon>
              <p>还没有上传任何文档，先拖入一个 PDF 或 Word 试试吧</p>
            </div>
          </template>
        </el-table>
      </div>

      <!-- 检索测试 -->
      <KnowledgeSearch />

      <!-- 文档预览弹窗 -->
      <DocumentPreviewDialog v-model="previewVisible" :doc="previewDoc" />
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Delete,
  FolderOpened,
  RefreshRight,
  UploadFilled,
  View,
  WarningFilled,
} from '@element-plus/icons-vue'
import dayjs from 'dayjs'
import {
  deleteDocument,
  getKnowledgeStatus,
  listDocuments,
  reindexAll,
  reindexDocument,
  uploadDocument,
} from '../../api/knowledge'
import DocumentPreviewDialog from './DocumentPreviewDialog.vue'
import KnowledgeSearch from './KnowledgeSearch.vue'

const acceptExt = '.pdf,.docx,.txt,.md,.markdown'
const allowExt = ['pdf', 'docx', 'txt', 'md', 'markdown']

const list = ref([])
const loading = ref(false)
const reindexing = ref(false)
const previewVisible = ref(false)
const previewDoc = ref(null)
const kbStatus = ref({ embedding_ready: true, collection_count: 0 })
let pollTimer = null

const stats = computed(() => {
  const total = list.value.length
  const ready = list.value.filter((d) => d.status === 'ready').length
  const processing = list.value.filter((d) => d.status === 'processing').length
  const chunks = list.value.reduce((sum, d) => sum + (d.chunk_count || 0), 0)
  return [
    { label: '文档总数', value: total, icon: 'Files', color: '#5b7cfa', bg: '#edf1ff' },
    { label: '已就绪', value: ready, icon: 'CircleCheck', color: '#67c23a', bg: '#eefaf0' },
    { label: '处理中', value: processing, icon: 'Loading', color: '#e6a23c', bg: '#fff7e6' },
    { label: '切片总数', value: chunks, icon: 'Collection', color: '#8e54e9', bg: '#f4ecff' },
  ]
})

const statusMeta = (status) =>
  ({
    processing: { label: '处理中', type: 'warning' },
    ready: { label: '已就绪', type: 'success' },
    failed: { label: '失败', type: 'danger' },
  })[status] || { label: status || '未知', type: 'info' }

function formatSize(size) {
  if (!size) return '0 B'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

function formatTime(time) {
  return time ? dayjs(time).format('YYYY-MM-DD HH:mm') : '-'
}

function syncPoll() {
  const hasProcessing = list.value.some((d) => d.status === 'processing')
  if (hasProcessing && !pollTimer) {
    pollTimer = setInterval(fetchList, 3000)
  } else if (!hasProcessing && pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

async function fetchList() {
  loading.value = true
  try {
    list.value = await listDocuments()
    syncPoll()
  } catch {
    /* 错误提示由 axios 拦截器统一处理 */
  } finally {
    loading.value = false
  }
}

async function fetchStatus() {
  try {
    kbStatus.value = await getKnowledgeStatus()
  } catch {
    kbStatus.value = { embedding_ready: false, collection_count: 0 }
  }
}

function beforeUpload(file) {
  const ext = (file.name.split('.').pop() || '').toLowerCase()
  if (!allowExt.includes(ext)) {
    ElMessage.error('仅支持 PDF / Word / TXT / Markdown 文档')
    return false
  }
  if (file.size > 20 * 1024 * 1024) {
    ElMessage.error('单个文件大小不能超过 20MB')
    return false
  }
  return true
}

async function handleUpload(options) {
  try {
    await uploadDocument(options.file, (e) => {
      options.onProgress({ percent: e.total ? (e.loaded / e.total) * 100 : 0 })
    })
    options.onSuccess({})
    ElMessage.success(`「${options.file.name}」已上传，正在后台解析入库`)
    fetchList()
  } catch (e) {
    options.onError(e)
  }
}

function handlePreview(row) {
  previewDoc.value = row
  previewVisible.value = true
}

async function handleReindex(row) {
  await reindexDocument(row.id)
  ElMessage.success(`已提交「${row.filename}」重建索引`)
  fetchList()
}

async function handleReindexAll() {
  if (!list.value.length) {
    ElMessage.warning('知识库还没有文档')
    return
  }
  try {
    await ElMessageBox.confirm('将重新解析并向量化全部文档，期间旧索引仍可用，确定继续？', '重建全部索引', {
      type: 'warning',
    })
  } catch {
    return
  }
  reindexing.value = true
  try {
    const res = await reindexAll()
    ElMessage.success(res.message || '已提交重建索引')
    fetchList()
  } finally {
    reindexing.value = false
  }
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(
      `确定要删除「${row.filename}」吗？相关向量索引会被一并清理，此操作不可恢复。`,
      '删除确认',
      { type: 'warning', confirmButtonText: '确 定', cancelButtonText: '取 消' }
    )
  } catch {
    return
  }
  await deleteDocument(row.id)
  ElMessage.success('删除成功')
  fetchList()
}

onMounted(() => {
  fetchList()
  fetchStatus()
})
onBeforeUnmount(() => {
  if (pollTimer) clearInterval(pollTimer)
})
</script>

<style scoped>
.page {
  min-height: 100%;
}

.content-inner {
  margin: 0 auto;
  padding: 22px 24px 40px;
}

.kb-status-alert {
  margin-bottom: 16px;
  border-radius: 10px;

  code {
    padding: 1px 5px;
    border-radius: 4px;
    background: #f5f7fa;
    color: #e6a23c;
    font-family: monospace;
  }
}

.panel {
  background: #fff;
  border-radius: 14px;
  box-shadow: 0 4px 16px rgba(31, 45, 61, 0.05);
  border: 1px solid #eef1f8;
  padding: 18px 20px 20px;
}

.hero {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  background: linear-gradient(120deg, #ffffff 0%, #f5f7ff 62%, #f3efff 100%);
}

.hero-text h2 {
  font-size: 20px;
  font-weight: 600;
  color: var(--text-main);
}

.hero-text p {
  margin-top: 6px;
  font-size: 13px;
  color: var(--text-sub);
}

.hero-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.stats {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 16px;
  margin-top: 18px;
}

.stat {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 16px 18px;
  background: #fff;
  border-radius: 14px;
  border: 1px solid #eef1f8;
  box-shadow: 0 4px 16px rgba(31, 45, 61, 0.05);
  transition: transform 0.2s, box-shadow 0.2s;
}

.stat:hover {
  transform: translateY(-2px);
  box-shadow: 0 10px 24px rgba(91, 124, 250, 0.12);
}

.stat-icon {
  width: 46px;
  height: 46px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.stat-info {
  display: flex;
  flex-direction: column;
}

.stat-value {
  font-size: 22px;
  font-weight: 700;
  color: var(--text-main);
  line-height: 1.2;
}

.stat-label {
  font-size: 13px;
  color: var(--text-sub);
}

.drop-zone {
  display: block;
  margin-top: 18px;
}

.drop-zone :deep(.el-upload) {
  display: block;
}

.drop-zone :deep(.el-upload-dragger) {
  border: 2px dashed #cdd6e8;
  border-radius: 14px;
  background: #fbfcff;
  padding: 26px 20px;
  transition: border-color 0.2s, background 0.2s;
}

.drop-zone :deep(.el-upload-dragger:hover) {
  border-color: var(--brand);
  background: var(--brand-light);
}

.drop-inner {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}

.drop-icon {
  color: var(--brand);
}

.drop-title {
  font-size: 14px;
  color: var(--text-main);
}

.drop-title em {
  color: var(--brand);
  font-style: normal;
  font-weight: 600;
}

.drop-tip {
  font-size: 12px;
  color: var(--text-sub);
}

.table-panel {
  margin-top: 18px;
}

.panel-head {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}

.panel-head h3 {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-main);
}

.panel-sub {
  font-size: 12px;
  color: var(--text-sub);
}

.file-cell {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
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

.file-name {
  font-weight: 600;
  color: #2b3a55;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.muted {
  color: #8a94a8;
  font-size: 13px;
}

.warn-icon {
  color: #f56c6c;
  margin-right: 8px;
  vertical-align: middle;
}

.empty {
  padding: 26px 0;
  color: var(--text-sub);
}

.empty p {
  margin-top: 8px;
  font-size: 13px;
}

@media (max-width: 1200px) {
  .stats {
    grid-template-columns: repeat(2, 1fr);
  }
}
</style>
