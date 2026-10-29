import request from './request'

// 知识库文档列表
export const listDocuments = () => request.get('/knowledge/documents')

// 上传文档：走 FormData，单篇文档可能较大且后台要解析入库，单独放宽超时
export const uploadDocument = (file, onProgress) => {
  const form = new FormData()
  form.append('file', file)
  return request.post('/knowledge/documents', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 120000,
    onUploadProgress: onProgress,
  })
}

// 删除文档（同时清理向量索引与磁盘文件）
export const deleteDocument = (id) => request.delete(`/knowledge/documents/${id}`)

// 重建单篇文档索引
export const reindexDocument = (id) => request.post(`/knowledge/documents/${id}/reindex`)

// 重建全部文档索引
export const reindexAll = () => request.post('/knowledge/reindex-all')

// 检索测试：返回命中的知识片段与相似度
export const searchKnowledge = (query, topK = 0) =>
  request.post('/knowledge/search', { query, top_k: topK })

// 文档预览：返回解析全文、切片列表与原文地址（解析较慢，单独放宽超时）
export const getDocumentContent = (id) =>
  request.get(`/knowledge/documents/${id}/content`, { timeout: 30000 })

// 知识库运行状态（Key 是否配置、向量库数量）
export const getKnowledgeStatus = () => request.get('/knowledge/status')
