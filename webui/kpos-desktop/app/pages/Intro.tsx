import { useEffect } from 'react';
import { Icon, KMark } from '../../shared/icons';
import './intro.css';

const sections = [
  ['kinds', '两种成片'],
  ['flow', '制作流程'],
  ['sources', '素材来源'],
  ['team', '工作区和额度'],
];

const steps = ['读取原文', '查来龙去脉', '写口播', '配音', '找现场视频和配图', '剪辑画面', '加字幕', '导出成片'];
const platforms = ['视频号', '抖音', 'TikTok', '快手', '小红书', 'Facebook'];
const sources = [
  ['news', '中文社新闻', '从推荐或热门新闻选题，点标题进入工作台，再选快讯或深度解析。'],
  ['link', '公众号文章', '贴公众号文章链接，提取标题、正文和配图，再做视频或图文。'],
  ['globe', '外站新闻', '粘贴泰文、英文等新闻链接，读取原文，整理成中文口播。'],
  ['upload', '手动上传', '用自己拍的图片和视频做成片，可以改写文案，也可以按原稿配音。'],
  ['image', '不做视频也行', '在「做图文」里找图、梳理来龙去脉，再复制文案发布。'],
];
const edits = [
  ['换画面', '换成本地图片或搜到的图，也可以删掉不需要的画面。'],
  ['改口播', '改完文案重新配音和剪辑，尽量保留原画面。'],
  ['选声音和节奏', '可调整配音音色、语速、背景音乐和音量。'],
  ['下载就能发', '下载竖屏视频，复制发布标题，再到平台上传。'],
];

export function Intro({ section }: { section: string | null }) {
  useEffect(() => {
    if (section) document.getElementById('intro-' + section)?.scrollIntoView();
  }, [section]);

  return (
    <div className="kpos-intro" lang="zh-CN">
      <header className="intro-header">
        <div className="intro-width">
          <a className="intro-brand" href="#/">
            <KMark size={36} />
            <span><strong>KPOS</strong><small>中文社传媒 · 剪辑工作台</small></span>
          </a>
          <nav aria-label="页面导航">
            {sections.map(([id, label]) => <a key={id} href={'#/?section=' + id}>{label}</a>)}
            <a href="/app-updates">App 更新记录</a>
          </nav>
          <a className="intro-button" href="#/login">用工号登录</a>
        </div>
      </header>

      <main>
        <section className="intro-hero">
          <div className="intro-width">
            <div className="intro-hero-copy">
              <span className="intro-eyebrow">中文社传媒内部系统</span>
              <h1>贴一条新闻链接<br />几分钟后拿到能发的<wbr /><span>竖屏视频</span></h1>
              <p>自动写口播、配音、找现场画面、加字幕，合成竖屏成片。</p>
              <div className="intro-buttons">
                <a className="intro-button intro-primary" href="#/login">用工号登录</a>
                <a className="intro-button intro-outline" href="#/?section=flow">看它怎么做一条视频</a>
              </div>
              <dl className="intro-counts">
                <div><dt>3 个国家</dt><dd>泰国 · 大马 · 越南，一个入口</dd></div>
                <div><dt>4 种来源</dt><dd>中文社、公众号、外站、上传</dd></div>
                <div><dt>6 个平台</dt><dd>视频号 抖音 TikTok 快手 小红书 FB</dd></div>
              </dl>
            </div>
            <div className="intro-demo" aria-label="剪辑工作台示例">
              <div className="intro-demo-card">
                <strong className="intro-demo-label">新闻链接</strong>
                <div className="intro-demo-input">湄赛河砷超标，国会紧急审议被卡住</div>
                <div className="intro-demo-kinds"><span>快讯</span><span>深度解析</span></div>
                <ol className="intro-demo-steps">
                  <li>读取原文 <span>完成</span></li>
                  <li>写口播 <span>完成</span></li>
                  <li className="is-current">配音、找画面 <span>进行中</span></li>
                  <li>剪辑、导出</li>
                </ol>
              </div>
              <div className="intro-demo-video">
                <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                  strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <rect x="6" y="2" width="12" height="20" rx="3" /><path d="M10.5 9.5v5l4-2.5z" />
                </svg>
                <span>成片预览示意<br />竖屏 9:16</span>
              </div>
            </div>
          </div>
        </section>

        <section className="intro-section" id="intro-kinds">
          <div className="intro-width">
            <h2>两种成片，按新闻的分量选</h2>
            <p>提交后可以先做别的，做好了在「生成记录」里查看。</p>
            <div className="intro-grid intro-two">
              <article className="intro-card intro-purple">
                <h3>快讯</h3><p>按原文改写口播，配音、配图、加字幕一次做完，适合当天要发的消息。</p>
                <dl className="intro-facts"><div><dt>适合</dt><dd>当天快报</dd></div><div><dt>素材</dt><dd>报道原文和配图</dd></div></dl>
              </article>
              <article className="intro-card intro-mint">
                <h3>深度解析</h3><p>查相关报道，理出来龙去脉，核对口播后再配音和剪辑。</p>
                <dl className="intro-facts"><div><dt>适合</dt><dd>梳理前因后果</dd></div><div><dt>制作提示</dt><dd>可指定重点角度</dd></div></dl>
              </article>
            </div>
          </div>
        </section>

        <section className="intro-section intro-sunken" id="intro-flow">
          <div className="intro-width">
            <h2>从链接到成片，一共 8 站</h2>
            <p>提交后可以查看制作进度，深度稿可以先审阅再出片。</p>
            <ol className="intro-flow">
              {steps.map((label, i) => (
                <li key={label} className={i === 2 ? 'is-review' : undefined}>
                  <span>第 {i + 1} 站{i === 2 ? ' · 审阅' : ''}</span><strong>{label}</strong>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section className="intro-section" id="intro-sources">
          <div className="intro-width">
            <h2>手上有什么，就从什么开始</h2>
            <p>新闻链接、现场素材或已有文案，都能作为剪辑起点。</p>
            <div className="intro-grid intro-three">
              {sources.map(([icon, title, description], i) => (
                <article className={'intro-card' + (i === 5 ? ' intro-purple' : '')} key={title}>
                  <Icon name={icon} size={22} /><h3>{title}</h3><p>{description}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section className="intro-section intro-sunken">
          <div className="intro-width intro-grid intro-two">
            <div>
              <h2>稿子有来源，才会出片</h2>
              <ul className="intro-checks">
                <li><Icon name="check" size={18} />按报道和时间线整理背景。</li>
                <li><Icon name="check" size={18} />注明各方说法，便于回查出处。</li>
                <li><Icon name="check" size={18} />成片前可以审阅或修改口播。</li>
              </ul>
            </div>
            <article className="intro-card intro-peach">
              <h3>KPOS 不会做的事</h3>
              <ul className="intro-checks">
                <li><Icon name="x" size={18} />把没核实的线索写成事实。</li>
                <li><Icon name="x" size={18} />为凑时长编造细节。</li>
                <li><Icon name="x" size={18} />把示意画面当作现场画面。</li>
              </ul>
            </article>
          </div>
        </section>

        <section className="intro-section">
          <div className="intro-width">
            <h2>出片之后还能改</h2>
            <p>系统生成的成片保留 7 天，上传作品保留 3 天。</p>
            <div className="intro-grid intro-four">
              {edits.map(([title, description]) => (
                <article className="intro-card" key={title}><h3>{title}</h3><p>{description}</p></article>
              ))}
            </div>
            <div className="intro-tags" aria-label="发布平台">{platforms.map(name => <span key={name}>{name}</span>)}</div>
          </div>
        </section>

        <section className="intro-section intro-sunken" id="intro-team">
          <div className="intro-width">
            <h2>三个国家的编辑部，一个入口</h2>
            <p>按工号进入所属工作区。负责多个国家的编辑，可以在工作台切换已获授权的工作区。</p>
            <div className="intro-tags"><span>泰国中文社</span><span>大马中文社</span><span>越南中文社</span></div>
            <div className="intro-grid intro-two">
              <article className="intro-card"><h3>工作区和额度</h3><p>可用的制作功能和额度以登录后的工作台为准。</p></article>
              <article className="intro-card"><h3>工号就是登录凭证</h3><p>用管理员分配的工号登录。没有工号或需要添加工作区，请联系管理员。</p></article>
            </div>
          </div>
        </section>

        <section className="intro-section">
          <div className="intro-width">
            <div className="intro-end intro-purple">
              <h2>今天的第一条，从贴一个链接开始</h2>
              <a className="intro-button" href="#/login">用工号登录 KPOS</a>
            </div>
          </div>
        </section>
      </main>
      <footer><div className="intro-width">kpos.com · 中文社传媒内部系统 <a href="/app-updates">App 更新记录</a></div></footer>
    </div>
  );
}
