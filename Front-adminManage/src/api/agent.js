import request from './request'

// 会话 CRUD（走 axios，自动带 token）
export const listConversations = () => request.get('/agent/conversations')
export const createConversation = () => request.post('/agent/conversations')
export const deleteConversation = (id) => request.delete(`/agent/conversations/${id}`)
export const saveConversation = (id, { title, messages }) =>
  request.put(`/agent/conversations/${id}`, { title, messages })

// AI 助手：SSE 流式对话（无状态，历史由调用方传入）
// useRag 为 true 时后端先检索知识库，并以 sources 事件回传引用片段
export function chatStream(
  messages,
  { signal, onChunk, onReasoning, onSources, useRag = false } = {}
) {
  return fetch('/api/agent/chat', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${localStorage.getItem('admin_token') || ''}`,
    },
    body: JSON.stringify({ messages, use_rag: useRag }),
    signal,
  }).then(async (res) => {
    if (!res.ok) {
      const data = await res.json().catch(() => ({}))
      throw new Error(data.detail || `请求失败（${res.status}）`)
    }

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      // 每个 SSE 事件以空行结尾，格式固定为两行：event: xxx / data: {...}
      let index
      while ((index = buffer.indexOf('\n\n')) !== -1) {
        const lines = buffer.slice(0, index).split('\n')
        buffer = buffer.slice(index + 2)
        if (lines.length < 2) continue
        const event = lines[0].slice(6).trim() // 去掉 "event:"
        const payload = JSON.parse(lines[1].slice(5).trim()) // 去掉 "data:"
        if (event === 'chunk') onChunk && onChunk(payload.delta)
        else if (event === 'reasoning') onReasoning && onReasoning(payload.delta)
        else if (event === 'sources') onSources && onSources(payload.items || [])
        else if (event === 'error') throw new Error(payload.message)
      }
    }
  })
}
