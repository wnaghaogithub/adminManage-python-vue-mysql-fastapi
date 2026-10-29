<template>
  <div class="agent">
    <!-- 左侧：会话列表 -->
    <aside class="sidebar">
      <div class="head">
        <el-button type="primary" class="new-btn" @click="newChat">＋ 新对话</el-button>
      </div>
      <div class="list">
        <div
          v-for="conv in conversations"
          :key="conv.id"
          class="item"
          :class="{ active: conv.id === currentId }"
          @click="select(conv.id)"
        >
          <span class="title">{{ conv.title }}</span>
          <el-icon class="del" @click.stop="remove(conv.id)"><Delete /></el-icon>
        </div>
      </div>
    </aside>

    <!-- 右侧：聊天区 -->
    <section class="chat">
      <div class="scroll" ref="scrollRef">
        <div class="chat-inner">
          <div v-if="!currentMessages.length" class="empty">
            <div class="empty-logo">
              <el-icon :size="30"><ChatDotRound /></el-icon>
            </div>
            <h2>我是 AI 助手 LangChain 版</h2>
            <p>由 DeepSeek + LangChain 驱动，可以回答你的问题</p>
          </div>
          <template v-for="(m, i) in currentMessages" :key="i">
            <div class="row" :class="m.role">
              <div v-if="m.role === 'assistant'" class="avatar">
                <el-icon :size="18"><ChatDotRound /></el-icon>
              </div>
              <div class="col">
                <div v-if="m.role === 'assistant' && m.reasoning" class="reasoning">
                  <div class="reasoning-head" @click="toggleReasoning(i)">
                    <span>思考过程</span>
                    <el-icon :class="{ open: !collapsedReasoning.has(i) }"><ArrowDown /></el-icon>
                  </div>
                  <div v-if="!collapsedReasoning.has(i)" class="reasoning-body">{{ m.reasoning }}</div>
                </div>
                <div class="bubble">
                  <span
                    v-if="m.role === 'assistant' && !m.content && generating && i === currentMessages.length - 1"
                    class="thinking"
                  ><i /><i /><i /></span>
                  <!-- AI 消息：Markdown 渲染成 HTML；用户消息：纯文本原样展示 -->
                  <div v-if="m.role === 'assistant' && m.content" class="md-body" v-html="renderMarkdown(m.content)"></div>
                  <div v-else-if="m.role === 'user'" class="plain">{{ m.content }}</div>
                </div>

                <!-- 引用来源：开启知识库增强时展示检索命中的片段 -->
                <div v-if="m.role === 'assistant' && m.ragUsed" class="sources">
                  <div class="sources-head" @click="toggleSources(i)">
                    <span>引用来源（{{ (m.sources || []).length }}）</span>
                    <el-icon :class="{ open: !collapsedSources.has(i) }"><ArrowDown /></el-icon>
                  </div>
                  <div v-if="!collapsedSources.has(i)" class="sources-body">
                    <div v-if="!(m.sources || []).length" class="sources-empty">
                      未在知识库中找到相关内容，已按通用模式回答
                    </div>
                    <div v-for="(s, si) in m.sources" :key="si" class="source-item">
                      <div class="source-meta">
                        <span class="source-file">{{ s.filename }}</span>
                        <span class="source-score">相似度 {{ Math.round((s.score || 0) * 100) }}%</span>
                      </div>
                      <div class="source-text">{{ s.content }}</div>
                    </div>
                  </div>
                </div>

                <div v-if="m.time" class="time">{{ m.time }}</div>
              </div>
            </div>
          </template>
        </div>

        <!-- HITL 授权流程：仿 CodeBuddy 交互式问答，密码输入/指标选择两步都嵌在对话流中
             （不像旧版那样用一个表单块放在聊天区底部——更符合对话式 AI 的交互习惯）。
             pendingAuth.value 的 type 决定渲染哪一步；submitAuth 统一处理两步提交，第二步的选项由 toggleMetric 切换。 -->
        <template v-if="pendingAuth">
          <div class="row assistant qa-row">
            <div class="avatar">
              <el-icon :size="18"><ChatDotRound /></el-icon>
            </div>
            <div class="col">
              <div class="bubble qa-bubble">
                <div class="qa-icon"><el-icon :size="14"><ChatDotRound /></el-icon></div>
                <div class="qa-body">
                  <div class="qa-message">{{ pendingAuth.value?.message || '需要您确认一项内容' }}</div>

                  <!-- 第一步：输入密码（密码输入框嵌在问答卡片里） -->
                  <template v-if="pendingAuth.value?.type === 'input_password'">
                    <div class="qa-input-row">
                      <div class="qa-input-wrap">
                        <el-input
                          v-model="authPassword"
                          type="password"
                          show-password
                          :placeholder="pendingAuth.value?.placeholder || '请输入密码'"
                          size="default"
                          :disabled="authSubmitting"
                          @keydown.enter.exact.prevent="submitAuth"
                        />
                        <button
                          type="button"
                          class="qa-send-btn"
                          :disabled="!authPassword || authSubmitting"
                          @click="submitAuth"
                        >
                          <el-icon :size="16"><Promotion /></el-icon>
                        </button>
                      </div>
                    </div>
                    <div v-if="pendingAuth.value?.hint" class="qa-hint">{{ pendingAuth.value.hint }}</div>
                  </template>

                  <!-- 第二步：选择指标（密码通过后展示四个可点选胶囊——可多选，自己控制提交时机） -->
                  <template v-else-if="pendingAuth.value?.type === 'select_metrics'">
                    <div class="qa-options">
                      <button
                        v-for="opt in pendingAuth.value?.options || []"
                        :key="opt.key"
                        type="button"
                        class="qa-option"
                        :class="{ active: authMetrics.has(opt.key) }"
                        :disabled="authSubmitting"
                        @click="toggleMetric(opt.key)"
                      >
                        <el-icon v-if="authMetrics.has(opt.key)" :size="14" class="qa-option-check"><Check /></el-icon>
                        <span class="qa-option-label">{{ opt.label }}</span>
                      </button>
                    </div>
                    <div class="qa-actions">
                      <button
                        type="button"
                        class="qa-submit-btn"
                        :disabled="authMetrics.size === 0 || authSubmitting"
                        @click="submitAuth"
                      >
                        提交查询
                        <span v-if="authMetrics.size > 0" class="qa-submit-count">({{ authMetrics.size }})</span>
                      </button>
                    </div>
                    <div v-if="pendingAuth.value?.hint" class="qa-hint">{{ pendingAuth.value.hint }}</div>
                  </template>
                </div>
              </div>
              <div class="auth-cancel">
                <el-button link size="small" :disabled="authSubmitting" @click="cancelAuth">取消授权</el-button>
              </div>
            </div>
          </div>
        </template>
      </div>

      <div class="input-box">
        <div class="input-inner">
          <div class="rag-bar">
            <el-switch v-model="ragEnabled" size="small" />
            <span class="rag-label">知识库增强</span>
            <span class="rag-tip">开启后回答将检索并引用「知识库」中的文档</span>
            <!-- checkpointer 记忆模式开关：与「知识库增强」对照学习的第二个开关 -->
            <el-switch v-model="memoryEnabled" size="small" class="mem-switch" />
            <span class="rag-label">对话记忆</span>
            <span class="rag-tip">开启后由后端 checkpointer 记住历史（工具人工授权依赖此模式）</span>
          </div>
          <el-input
            v-model="draft"
            type="textarea"
            :rows="3"
            resize="none"
            placeholder="给 AI 助手（LangChain 版）发送消息"
            @keydown.enter.exact.prevent="send"
          />
          <div class="actions">
            <el-button v-if="!generating" type="primary" round :disabled="!draft.trim()" @click="send">
              发送
            </el-button>
            <el-button v-else type="danger" round @click="stop">停止</el-button>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { ArrowDown, ChatDotRound, Delete, Promotion, Check } from '@element-plus/icons-vue'
import {
  chatStream,
  createConversation,
  deleteConversation,
  generateTitle,
  listConversations,
  resumeStream,
  saveConversation,
} from '../../api/agentLangchain'
import { renderMarkdown } from '../../utils/markdown'

// 会话存数据库，通过 API 读写（与现有 AI 助手共用同一张表）
const conversations = ref([]) // [{ id, title, messages: [{ role, content }] }]
const currentId = ref(null)
const draft = ref('')
const generating = ref(false)
const scrollRef = ref()
const abortCtrl = ref(null)
// 是否开启知识库增强检索（默认开启）
const ragEnabled = ref(false)
// 是否开启对话记忆（checkpointer 模式，默认关闭走全量历史模式）：
// 开启后每次只把「最新一条 user 消息」发给后端，历史由后端 InMemorySaver
// 按 thread_id（= 会话 id）自动带出；后端重启记忆即失（教学演示用内存版）
const memoryEnabled = ref(false)
// 记录哪些消息的「思考过程」被收起（默认全部展开，按消息索引）
const collapsedReasoning = reactive(new Set())
// 记录哪些消息的「引用来源」被收起（默认展开，按消息索引）
const collapsedSources = reactive(new Set())
// HITL 授权流程：后端 interrupt() 后暂停，把授权数据暂存在这里；提交后调 resumeStream 继续。
// pendingAuth.value = { id, value: { message, metrics, required_fields } }，null 时表单隐藏。
const pendingAuth = ref(null)
const authPassword = ref('')
// 多选用 reactive(Set)：add/delete/has/size 全部走 collection handler，
// 不需要手动 reassign 触发更新。reset 时直接清空原 Set，不重新 new 一个避免破坏响应式代理。
const authMetrics = reactive(new Set())
const authSubmitting = ref(false)
// 记录 interrupt 触发时正在流的那条 assistant 消息（reactive 代理对象），
// resume 后的 chunk/reasoning 继续往里追加，保持「同一轮对话」视觉连续。
const authReply = ref(null)

const currentConv = computed(() => conversations.value.find((c) => c.id === currentId.value))
const currentMessages = computed(() => currentConv.value?.messages || [])

async function newChat() {
  if (generating.value) abortCtrl.value?.abort()
  // 已存在空会话（无消息）时直接切过去，避免反复新建空会话
  const empty = conversations.value.find((c) => !c.messages.length)
  if (empty) {
    currentId.value = empty.id
    draft.value = ''
    return
  }
  const conv = await createConversation()
  conversations.value.unshift(conv)
  currentId.value = conv.id
  draft.value = ''
  scrollToBottom()
}

function select(id) {
  if (id === currentId.value) return
  if (generating.value) abortCtrl.value?.abort()
  currentId.value = id
  scrollToBottom()
}

async function remove(id) {
  if (generating.value) abortCtrl.value?.abort()
  deleteConversation(id).catch(() => {})
  conversations.value = conversations.value.filter((c) => c.id !== id)
  if (currentId.value === id) {
    currentId.value = conversations.value[0]?.id ?? null
    if (!conversations.value.length) await newChat()
  }
}

async function send() {
  const text = draft.value.trim()
  if (!text || generating.value) return
  draft.value = ''

  const conv = currentConv.value
  conv.messages.push({ role: 'user', content: text, time: now() })
  conv.messages.push({
    role: 'assistant',
    content: '',
    reasoning: '',
    ragUsed: ragEnabled.value,
    sources: [],
    time: now(),
  })
  // 从 reactive 数组取回代理对象，否则逐字更新不触发响应式，会“一次性返回”
  const reply = conv.messages[conv.messages.length - 1]
  generating.value = true
  scrollToBottom()

  const history = conv.messages.slice(0, -1).map((m) => ({ role: m.role, content: m.content }))

  // 对话记忆（checkpointer）模式：只发本轮新增的 user 消息（增量），
  // 历史由后端按 thread_id（= 会话 id）从检查点带出；全量历史模式则整段 history 都发。
  // 注意 generateTitle 仍用完整 history（自动命名需要看上下文，与记忆模式无关）。
  const chatMessages = memoryEnabled.value ? [{ role: 'user', content: text }] : history

  // 首轮对话：调用后端 LangChain 结构化输出接口自动生成会话标题。
  // 先用「截取前 20 字符」兜底立即展示，接口成功后覆盖为模型提炼的标题，失败则保留兜底，不影响对话。
  if (conv.title === '新对话') {
    conv.title = text.replace(/\n/g, ' ').slice(0, 20)
    generateTitle(history)
      .then((data) => {
        if (data && data.title) conv.title = data.title
      })
      .catch(() => {})
  }

  abortCtrl.value = new AbortController()
  try {
    await chatStream(chatMessages, {
      signal: abortCtrl.value.signal,
      useRag: ragEnabled.value,
      useCheckpointer: memoryEnabled.value,
      conversationId: memoryEnabled.value ? conv.id : null,
      onChunk: (delta) => {
        reply.content += delta
        scrollToBottom()
      },
      onReasoning: (delta) => {
        reply.reasoning += delta
        scrollToBottom()
      },
      onSources: (items) => {
        reply.sources = items
      },
      // HITL 流程：模型调用 get_dashboard_stats 时后端 interrupt() 暂停，推送 interrupt 事件。
      // 注意：此时不要清 generating——授权表单提交后还要 resume，状态保持「生成中」。
      onInterrupt: (payload) => {
        pendingAuth.value = payload
        authReply.value = reply
        authPassword.value = ''
        authMetrics.clear()
        // 让用户先看到思考过程（若有）+ 表单，再决定是否授权
        scrollToBottom()
      },
    })
  } catch (e) {
    if (e.name !== 'AbortError') reply.content += `\n（请求失败：${e.message}）`
  } finally {
    // HITL 中断时 pendingAuth 非空，generating 不在这里清——等 submitAuth 完成后再清
    if (!pendingAuth.value) {
      generating.value = false
      abortCtrl.value = null
      scrollToBottom()
      // 每轮结束落库：标题 + 完整消息（含思考过程、引用来源与时间戳）
      saveConversation(conv.id, {
        title: conv.title,
        messages: conv.messages.map((m) => ({
          role: m.role,
          content: m.content,
          reasoning: m.reasoning,
          ragUsed: m.ragUsed,
          sources: m.sources,
          time: m.time,
        })),
      }).catch(() => {})
    }
  }
}

// 提交 HITL 授权（第一步：密码 / 第二步：指标——多选）——根据当前 stage 决定提交什么字段。
// 教程《分步问答》：DashboardAuthMiddleware 在一次 wrap_tool_call 内连续两次 interrupt，
// 前端每次提交对应字段；后端中断后会关流（resumeStream 的 promise 正常 resolve），
// 因此用 flag 区分「进入了下一阶段」vs「授权完成、整轮结束」。
async function submitAuth() {
  if (!pendingAuth.value || !authReply.value) return
  const stage = pendingAuth.value?.value?.type
  const resumeData =
    stage === 'input_password'
      ? { password: authPassword.value }
      : { metrics: Array.from(authMetrics) }

  authSubmitting.value = true
  const reply = authReply.value
  const convId = currentId.value
  abortCtrl.value = new AbortController()
  let nextStage = false
  try {
    await resumeStream(convId, resumeData, {
      signal: abortCtrl.value.signal,
      onChunk: (delta) => {
        reply.content += delta
        scrollToBottom()
      },
      onReasoning: (delta) => {
        reply.reasoning += delta
        scrollToBottom()
      },
      onSources: (items) => {
        reply.sources = items
      },
      onInterrupt: (payload) => {
        // 紧接而来的下一个 interrupt（比如密码通过 → 指标选择）
        nextStage = true
        pendingAuth.value = payload
        authPassword.value = ''
        authMetrics.clear()
        scrollToBottom()
      },
    })
    // 流正常结束且没进入下一阶段 = 授权完成，整轮收尾
    if (!nextStage) {
      pendingAuth.value = null
      authReply.value = null
      generating.value = false
      abortCtrl.value = null
      scrollToBottom()
      saveConversation(convId, {
        title: conversations.value.find((c) => c.id === convId)?.title || '',
        messages: conversations.value
          .find((c) => c.id === convId)
          ?.messages.map((m) => ({
            role: m.role,
            content: m.content,
            reasoning: m.reasoning,
            ragUsed: m.ragUsed,
            sources: m.sources,
            time: m.time,
          })) || [],
      }).catch(() => {})
    }
  } catch (e) {
    if (e.name !== 'AbortError') reply.content += `\n（授权恢复失败：${e.message}）`
    pendingAuth.value = null
    authReply.value = null
    generating.value = false
    abortCtrl.value = null
  } finally {
    authSubmitting.value = false
  }
}

// 第二步专用：点选只是切换多选状态，不自动提交（用户点底部「提交查询」按钮才发起）。
function toggleMetric(key) {
  if (authMetrics.has(key)) {
    authMetrics.delete(key)
  } else {
    authMetrics.add(key)
  }
}

// 取消授权：直接清状态，不调 resume——后端 LangGraph 暂停点会被下次同 thread_id 的对话覆盖。
function cancelAuth() {
  pendingAuth.value = null
  authReply.value = null
  authPassword.value = ''
  authMetrics.clear()
  generating.value = false
  abortCtrl.value?.abort()
  abortCtrl.value = null
  if (currentConv.value?.messages?.length) {
    const last = currentConv.value.messages[currentConv.value.messages.length - 1]
    if (last.role === 'assistant' && !last.content && !last.reasoning) {
      last.content = '（已取消授权）'
    }
  }
  scrollToBottom()
}

function stop() {
  abortCtrl.value?.abort()
}

// 生成「年月日 时分秒」时间字符串，用于消息时间戳
function now() {
  const d = new Date()
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

// 展开 / 收起某条消息的「思考过程」
function toggleReasoning(i) {
  if (collapsedReasoning.has(i)) collapsedReasoning.delete(i)
  else collapsedReasoning.add(i)
}

// 展开 / 收起某条消息的「引用来源」
function toggleSources(i) {
  if (collapsedSources.has(i)) collapsedSources.delete(i)
  else collapsedSources.add(i)
}

function scrollToBottom() {
  nextTick(() => {
    const el = scrollRef.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

onMounted(async () => {
  conversations.value = await listConversations()
  if (conversations.value.length) {
    currentId.value = conversations.value[0].id
  } else {
    await newChat()
  }
})
</script>

<style lang="scss" scoped>
.agent {
  height: 100%;
  display: flex;
  background: #fff;

  // 左侧会话列表
  .sidebar {
    width: 260px;
    flex-shrink: 0;
    display: flex;
    flex-direction: column;
    background: #f9f9f9;
    border-right: 1px solid var(--border);

    .head {
      padding: 16px;
      border-bottom: 1px solid var(--border);

      .new-btn {
        width: 100%;
        border-radius: 20px;
      }
    }

    .list {
      flex: 1;
      min-height: 0;
      overflow-y: auto;
      padding: 8px;

      .item {
        display: flex;
        align-items: center;
        gap: 8px;
        padding: 10px 12px;
        margin-bottom: 2px;
        border-radius: 10px;
        cursor: pointer;
        font-size: 14px;
        color: var(--text-main);

        &:hover {
          background: #ececec;
        }

        &.active {
          background: #e6ebff;
          color: var(--brand);
        }

        .title {
          flex: 1;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }

        .del {
          display: none;
          color: #9aa7bd;

          &:hover {
            color: #f56c6c;
          }
        }

        &:hover .del {
          display: inline-flex;
        }
      }
    }
  }

  // 右侧聊天区
  .chat {
    flex: 1;
    min-width: 0;
    min-height: 0;
    display: flex;
    flex-direction: column;

    .scroll {
      flex: 1;
      min-height: 0;
      overflow-y: auto;
      padding: 32px 24px;

      .chat-inner {
        max-width: 1080px;
        margin: 0 auto;

        .empty {
          padding: 80px 0;
          text-align: center;
          color: var(--text-sub);

          .empty-logo {
            width: 60px;
            height: 60px;
            margin: 0 auto 16px;
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            color: #fff;
            background: var(--brand-gradient);
          }

          h2 {
            color: var(--text-main);
            margin-bottom: 8px;
          }
        }

        .row {
          display: flex;
          margin-bottom: 24px;

          &.assistant {
            .avatar {
              width: 34px;
              height: 34px;
              flex-shrink: 0;
              margin-right: 12px;
              border-radius: 50%;
              display: flex;
              align-items: center;
              justify-content: center;
              color: #fff;
              background: var(--brand-gradient);
            }

            .bubble {
              background: transparent;
              color: var(--text-main);
              border: none;
              padding: 6px 0;
            }

            .col {
              align-items: flex-start;
            }
          }

          &.user {
            justify-content: flex-end;

            .bubble {
              background: var(--brand-gradient);
              color: #fff;
              padding: 10px 16px;
              border-radius: 16px;
              border-bottom-right-radius: 4px;
            }

            .col {
              align-items: flex-end;
            }
          }

          .col {
            display: flex;
            flex-direction: column;
            max-width: 76%;
            min-width: 0;
          }

          .bubble {
            font-size: 15px;
            line-height: 1.7;
            word-break: break-word;

            .plain {
              white-space: pre-wrap; // 用户消息保留手动换行
            }

            .thinking {
              display: inline-flex;
              gap: 5px;
              align-items: center;
              padding: 4px 2px;

              i {
                width: 7px;
                height: 7px;
                border-radius: 50%;
                background: var(--brand);
                animation: thinking-bounce 1.2s infinite ease-in-out;

                &:nth-child(2) {
                  animation-delay: 0.15s;
                }

                &:nth-child(3) {
                  animation-delay: 0.3s;
                }
              }
            }
          }

          .reasoning {
            align-self: stretch;
            margin-bottom: 6px;
            background: #f4f6fb;
            border: 1px solid var(--border);
            border-radius: 10px;
            overflow: hidden;
            font-size: 13px;
            color: #6b7280;

            .reasoning-head {
              display: flex;
              align-items: center;
              gap: 6px;
              padding: 6px 12px;
              cursor: pointer;
              user-select: none;

              .el-icon {
                transition: transform 0.2s;

                &.open {
                  transform: rotate(180deg);
                }
              }
            }

            .reasoning-body {
              padding: 8px 12px 10px;
              line-height: 1.6;
              white-space: pre-wrap;
              word-break: break-word;
              border-top: 1px solid var(--border);
            }
          }

          .sources {
            align-self: stretch;
            margin-top: 8px;
            background: #f7f9ff;
            border: 1px solid var(--border);
            border-radius: 10px;
            overflow: hidden;
            font-size: 13px;

            .sources-head {
              display: flex;
              align-items: center;
              gap: 6px;
              padding: 7px 12px;
              cursor: pointer;
              user-select: none;
              color: var(--brand-dark);
              font-weight: 600;

              .el-icon {
                transition: transform 0.2s;

                &.open {
                  transform: rotate(180deg);
                }
              }
            }

            .sources-body {
              padding: 4px 12px 12px;
              display: flex;
              flex-direction: column;
              gap: 8px;
              border-top: 1px solid var(--border);
            }

            .sources-empty {
              padding-top: 8px;
              color: var(--text-sub);
            }

            .source-item {
              padding: 8px 10px;
              border-radius: 8px;
              background: #fff;
              border: 1px solid #eaeefb;

              .source-meta {
                display: flex;
                align-items: center;
                justify-content: space-between;
                gap: 10px;
                margin-bottom: 4px;
              }

              .source-file {
                color: var(--brand);
                font-weight: 600;
              }

              .source-score {
                color: var(--text-sub);
                font-size: 12px;
              }

              .source-text {
                color: #5b6879;
                line-height: 1.6;
                word-break: break-word;
              }
            }
          }

          .time {
            margin-top: 4px;
            font-size: 12px;
            color: #9aa7bd;
            user-select: none;
          }
        }
      }
    }

    // HITL 授权问答卡（仿 CodeBuddy 交互式问答样式）：
    //   密码阶段：消息文本 + 密码输入框 + 「确认」按钮
    //   指标阶段：消息文本 + 四个可点选选项卡
    // 跟普通 assistant 消息共用 .row.assistant 容器，仅扩展气泡内的内容布局。
    .qa-row {
      // 问答题与普通消息视觉一致（左侧头像 + 右侧气泡），无额外间距
      .col {
        align-items: flex-start;
        max-width: 1080px;
         margin: 0 auto;
      }
    }

    .qa-bubble {
      // 仿 CodeBuddy HITL 卡片：白底 + 中性细描边，不再用警示黄
      background: #ffffff !important;
      border: 1px solid #e5e7eb;
      box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
      padding: 14px 16px !important;
      border-radius: 12px;
      max-width: 540px;
      min-width: 280px;

      .qa-icon {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 18px;
        height: 18px;
        margin-right: 6px;
        color: var(--brand);
        vertical-align: -3px;
      }

      .qa-body {
        display: inline-block;
        vertical-align: top;
        width: calc(100% - 26px);
      }

      .qa-message {
        font-size: 14px;
        font-weight: 500;
        color: var(--text-main);
        line-height: 1.6;
        margin-bottom: 12px;
      }

      .qa-hint {
        margin-top: 10px;
        font-size: 12px;
        color: #94a3b8;
        line-height: 1.5;
      }

      .qa-input-row {
        display: flex;
        gap: 8px;
        align-items: center;
      }

      .qa-input-wrap {
        position: relative;
        width: 100%;
        display: flex;
        align-items: center;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        background: #fff;
        padding-right: 6px;
        transition: border-color 0.15s, box-shadow 0.15s;

        &:focus-within {
          border-color: var(--brand);
          box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.12);
        }

        :deep(.el-input) {
          flex: 1;
        }
        :deep(.el-input__wrapper) {
          box-shadow: none !important;
          background: transparent !important;
          padding-left: 12px;
        }
      }

      .qa-send-btn {
        flex-shrink: 0;
        width: 32px;
        height: 32px;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        border: none;
        border-radius: 8px;
        background: var(--brand);
        color: #fff;
        cursor: pointer;
        transition: background 0.15s, transform 0.15s;

        &:hover:not(:disabled) {
          background: var(--brand-dark);
          transform: translateY(-1px);
        }
        &:disabled {
          background: #cbd5e1;
          cursor: not-allowed;
        }
      }

      .qa-options {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 8px;
        margin-top: 2px;

        .qa-option {
          appearance: none;
          cursor: pointer;
          display: inline-flex;
          align-items: center;
          gap: 6px;
          padding: 9px 14px;
          font-size: 13px;
          color: #475569;
          background: #f8fafc;
          border: 1px solid #e2e8f0;
          border-radius: 999px;
          text-align: left;
          transition: all 0.15s ease;

          &:hover:not(:disabled) {
            border-color: var(--brand);
            color: var(--brand-dark);
            background: #fff;
          }

          &.active {
            border-color: var(--brand);
            background: rgba(99, 102, 241, 0.08);
            color: var(--brand-dark);
            font-weight: 600;
            box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.12);
          }

          &:disabled {
            cursor: not-allowed;
            opacity: 0.55;
          }

          .qa-option-check {
            color: var(--brand);
          }
          .qa-option-label {
            line-height: 1;
          }
        }
      }

      .qa-actions {
        display: flex;
        justify-content: flex-end;
        margin-top: 10px;
      }

      .qa-submit-btn {
        appearance: none;
        border: none;
        cursor: pointer;
        display: inline-flex;
        align-items: center;
        gap: 4px;
        padding: 7px 16px;
        font-size: 13px;
        font-weight: 500;
        color: #fff;
        background: var(--brand);
        border-radius: 8px;
        transition: background 0.15s, transform 0.1s;

        &:hover:not(:disabled) {
          background: var(--brand-dark);
        }
        &:active:not(:disabled) {
          transform: translateY(1px);
        }
        &:disabled {
          background: #cbd5e1;
          cursor: not-allowed;
        }

        .qa-submit-count {
          font-size: 12px;
          opacity: 0.9;
        }
      }
    }

    .auth-cancel {
      margin-top: 4px;
      padding-left: 4px;
    }

    .input-box {
      flex-shrink: 0;
      padding: 12px 24px 20px;
      background: #fff;

      .input-inner {
        max-width: 1080px;
        margin: 0 auto;

        .rag-bar {
          display: flex;
          align-items: center;
          gap: 8px;
          margin-bottom: 8px;
          padding-left: 2px;

          // 两个开关之间的间距分隔
          .mem-switch {
            margin-left: 16px;
          }

          .rag-label {
            font-size: 13px;
            font-weight: 600;
            color: var(--text-main);
          }

          .rag-tip {
            font-size: 12px;
            color: var(--text-sub);
          }
        }
      }

      :deep(.el-textarea__inner) {
        border-radius: 16px;
        background: #f4f6fb;
        box-shadow: none;
        border: none;
        padding: 12px 16px;
      }

      .actions {
        margin-top: 10px;
        text-align: right;

        .el-button {
          border-radius: 20px;
        }
      }
    }
  }
}

@keyframes thinking-bounce {
  0%,
  60%,
  100% {
    transform: translateY(0);
    opacity: 0.4;
  }
  30% {
    transform: translateY(-4px);
    opacity: 1;
  }
}
</style>

<!--
  非 scoped 样式块：v-html 渲染出来的 Markdown 内容没有 data-v 作用域属性，
  scoped 选择器匹配不到它们，所以 Markdown 正文样式单独放在这个普通样式块里。
-->
<style lang="scss">
/* AI 消息的 Markdown 正文排版（对应 .md-body） */
.md-body {
  font-size: 15px;
  line-height: 1.7;
  color: var(--text-main);

  // 段落
  p {
    margin: 0 0 10px;
    &:last-child {
      margin-bottom: 0;
    }
  }

  // 标题
  h1,
  h2,
  h3,
  h4,
  h5,
  h6 {
    margin: 16px 0 8px;
    font-weight: 600;
    line-height: 1.4;
    color: var(--text-main);
  }
  h1 { font-size: 22px; }
  h2 { font-size: 19px; }
  h3 { font-size: 17px; }
  h4,
  h5,
  h6 { font-size: 15px; }

  // 行内代码
  code {
    padding: 2px 6px;
    border-radius: 4px;
    background: #f0f2f7;
    color: #c0392b;
    font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
    font-size: 13px;
  }

  // 代码块：布局由这里控制，配色交给 highlight.js 主题（github.css）
  pre.hljs {
    margin: 12px 0;
    padding: 14px 16px;
    border-radius: 8px;
    background: #f6f8fa;
    overflow-x: auto;
    font-size: 13px;
    line-height: 1.6;

    code {
      padding: 0;
      background: transparent;
      color: inherit; // 基础文字继承 pre 颜色；关键字等 span 仍用自己的高亮色
      white-space: pre;
    }
  }

  // 列表
  ul,
  ol {
    margin: 0 0 10px;
    padding-left: 22px;
  }
  li { margin: 2px 0; }
  ul { list-style: disc; }
  ol { list-style: decimal; }

  // 引用
  blockquote {
    margin: 12px 0;
    padding: 6px 14px;
    border-left: 4px solid var(--brand);
    border-radius: 0 6px 6px 0;
    background: var(--brand-light);
    color: var(--text-sub);

    p { margin: 0; }
  }

  // 链接
  a {
    color: var(--brand);
    text-decoration: none;
    &:hover { text-decoration: underline; }
  }

  // 表格
  table {
    margin: 12px 0;
    width: 100%;
    border-collapse: collapse;
    font-size: 14px;
  }
  th,
  td {
    padding: 6px 12px;
    border: 1px solid var(--border);
    text-align: left;
  }
  th {
    background: #f4f6fb;
    font-weight: 600;
  }

  // 分隔线
  hr {
    margin: 16px 0;
    border: none;
    border-top: 1px solid var(--border);
  }

  // 图片
  img {
    max-width: 100%;
    border-radius: 6px;
  }
}
</style>
