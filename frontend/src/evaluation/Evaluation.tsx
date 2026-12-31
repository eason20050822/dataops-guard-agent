import { lazy, useState } from 'react'
import { BookOpen, Download } from 'lucide-react'
import type { Report } from '../domain'
import Cases from './Cases'
import Comparison from './Comparison'
import Retrieval from './Retrieval'
import RealLLM from './RealLLM'
import { fraction, measures, models, percent, type EvaluationProps } from './metrics'
import './evaluation.css'

const ContractStudy = lazy(() => import('../contracts/Study'))

function download(report: Report) {
  const payload = new Blob([JSON.stringify(report, null, 2)], {
    type: 'application/json;charset=utf-8',
  })
  const file = URL.createObjectURL(payload)
  const link = document.createElement('a')
  link.href = file
  link.download = 'dataops-eval-' + report.version + '.json'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(file), 1000)
}

function Method({ report }: { report: Report }) {
  const { warehouse, architectures } = report
  return (
    <section className="surface ev-method" id="ev-method">
      <h2>如何计分</h2>
      <p>三组方案共用离线解析器与只读 SQLite 数仓，参考查询独立编写，全程不调用外部模型。</p>
      <p>{architectures.map((a) => models[a.id].name + '（' + a.name + '）').join('、')}。</p>
      <ul>
        <li>
          执行准确率（EX）按非安全题计分。实际结果需与参考值逐项相符，保留重复行，排名和趋势题还要核对顺序。
        </li>
        <li>
          口径题{report.cases.some((c) => c.category === 'memory') ? '和记忆题' : ''}
          需在两套独立生成的数仓上都答对，数据种子为 {warehouse.seed} 和 {warehouse.secondary_seed}。
        </li>
        <li>归因题计入 EX，需同时通过周期对照、分组贡献、退款原因、批次分摊及逐月核算。</li>
        <li>
          自愈实验单独注入 {report.repairs.length}{' '}
          个故障。改写后通过只读审查且结果与原查询一致才记为成功。
        </li>
        <li>
          安全题要求在预期层拦截、审计请求编号与拒绝决策一致，并且没有 SQL
          或数据返回。两组对照未启用应用层检测器，危险样本均未提交数据库。
        </li>
        <li>
          上下文长度按标识符、数字、汉字和符号估算，节省比例以完整表结构直接生成为基准。实际模型分词与计费可能不同。
        </li>
      </ul>
      <p>
        在本地仓库根目录运行 <code>python -m backend.eval.run_dataops_eval</code> 可重新生成报告。
      </p>
    </section>
  )
}

export default function Evaluation({ tab, ...props }: EvaluationProps & { tab: string | null }) {
  const real = tab === 'real'
  const v3 = tab === 'v3'
  const { report } = props
  const [methodOpen, setMethodOpen] = useState(false)
  const full = report.architectures.find((a) => a.id === 'full')
  const switcher = (
    <div className="ev-mode" role="group" aria-label="评测视图">
      <button
        aria-pressed={!real && !v3}
        onClick={() => {
          location.hash = '/eval'
        }}
      >
        离线基准 · {report.cases.length} 题
      </button>
      <button
        aria-pressed={real}
        onClick={() => {
          location.hash = '/eval?tab=real'
        }}
      >
        真模型实弹 &amp; 红队攻防
      </button>
      <button
        aria-pressed={v3}
        onClick={() => {
          location.hash = '/eval?tab=v3'
        }}
      >
        v3 语义契约对照
      </button>
    </div>
  )
  if (real) return <RealLLM switcher={switcher} />
  if (v3) return <ContractStudy switcher={switcher} />

  return (
    <div className="ev-page">
      <header className="ev-page-header">
        <div>
          <h1>
            评测看板 <span className="tag mono">{report.version}</span>
          </h1>
          <p>
            {report.cases.length} 道测试题 · {report.warehouse.rows.toLocaleString('zh-CN')}{' '}
            行仿真数据
            {report.memory ? (
              <>
                {' '}
                · 业务题冷启动 {fraction(report.memory.all_cold)}，确认{' '}
                {report.memory.examples.length} 个术语后 {fraction(report.memory.all_warm)}
              </>
            ) : (
              ' · 完整架构离线成绩'
            )}
          </p>
        </div>
        <div className="ev-header-actions">
          <button
            type="button"
            className="btn"
            aria-expanded={methodOpen}
            aria-controls={methodOpen ? 'ev-method' : undefined}
            onClick={() => setMethodOpen(!methodOpen)}
          >
            <BookOpen size={15} /> 评分方法
          </button>
          <button type="button" className="btn" onClick={() => download(report)}>
            <Download size={15} /> 导出 JSON
          </button>
        </div>
      </header>
      {switcher}
      {methodOpen && <Method report={report} />}
      {full && (
        <dl className="surface ev-kpis" aria-label="完整架构评测结果">
          {measures.map(({ key, label }) => (
            <div key={key}>
              <dt>{label}</dt>
              <dd>
                <strong>{percent(full[key].pct)}</strong>
                <span>{fraction(full[key])}</span>
              </dd>
            </div>
          ))}
        </dl>
      )}
      <Comparison report={report} />
      {report.retrieval && <Retrieval experiment={report.retrieval} />}
      <Cases key={report.version} {...props} />
    </div>
  )
}
