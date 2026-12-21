// English / 中文 (Shan, 2026-12-18: one program, with a switch). English stays the default and the reference: every
// text is made in English, here or by the programs behind the page, and turned into Chinese only when it is shown.
// tr() is for texts that come from the programs (state, checks, command, cameras); T(en, zh) for texts made here.
// A text tr() does not know is shown in English as it is: nothing is lost, it only stays English (tests/test_lang.py
// lists those).
//
// The choice is kept in saved.json by the state program (the same file as the baseline), so the live window and the
// dry run share it. ?lang=en or ?lang=zh in the address wins and is not saved (the tests use it).

export let lang = 'en';
const hooks = [];
export function onLang(f) { hooks.push(f); }
export function setLang(l) {
  l = l === 'zh' ? 'zh' : 'en';
  if (l === lang) return;
  lang = l;
  document.documentElement.lang = l === 'zh' ? 'zh-CN' : 'en';
  applyStatic();
  for (const f of hooks) f(l);
}
export const T = (en, zh) => (lang === 'zh' ? zh : en);

// ------------------------------------------------------------------ the fixed texts in index.html
const STATIC = {
  'Connecting': '正在连接', 'Free': '自由', 'Top': '俯视', 'Side': '侧视', 'Sky': '看天',
  'Drag to turn, wheel to zoom, right-drag to move': '拖动旋转，滚轮缩放，右键拖动平移',
  'From straight above, north up': '从正上方看，北在上',
  'Along the star: heights. Press again: along the baseline, tube tilt': '顺着星的方向看：看高度。再按一次：顺着基线看，看镜筒倒多少',
  'Stand beside Navis and look up; drag to turn your head': '站在 Navis 旁边抬头看；拖动来转头',
  'Star name': '星名', 'Baseline (m)': '基线（米）', 'Now': '现在', 'Constellations': '星座连线',
  'Solid: measured. See-through: from steps or typed in. Faint: not known.': '实的：测量的。半透明：按步数推算或手填的。很淡：不知道。',
  'Cameras': '相机', 'Brightness': '亮度', 'Marks': '标记', 'Close (Esc)': '关闭（Esc）', 'Not connected': '没连上',
  'EMERGENCY STOP': '急停', 'Switch to English': '切换成英文', 'Switch to Chinese': '切换成中文',
};
function applyStatic() {
  for (const el of document.querySelectorAll('[data-i18n]')) {
    if (el.dataset.en === undefined) el.dataset.en = el.textContent;
    el.textContent = lang === 'zh' ? (STATIC[el.dataset.en] ?? el.dataset.en) : el.dataset.en;
  }
  for (const el of document.querySelectorAll('[data-i18n-title]')) {
    if (el.dataset.enTitle === undefined) el.dataset.enTitle = el.title;
    el.title = lang === 'zh' ? (STATIC[el.dataset.enTitle] ?? el.dataset.enTitle) : el.dataset.enTitle;
  }
  for (const el of document.querySelectorAll('[data-i18n-ph]')) {
    if (el.dataset.enPh === undefined) el.dataset.enPh = el.placeholder;
    el.placeholder = lang === 'zh' ? (STATIC[el.dataset.enPh] ?? el.dataset.enPh) : el.dataset.enPh;
  }
}

// ------------------------------------------------------------------ texts from the programs
const LR = { left: '左', right: '右' };
const MODE = { TEST: '测试', REPLAY: '回放', LIVE: '真机' };
const names = s => tr(s).replace(/ and /g, ' 和 ').replace(/, /g, '、');      // "Navis and Sinistra", "a, b"
const sp = s => (/[\u4e00-\u9fff]/.test(s) ? s : ' ' + s + ' ');            // spaces around a name, none around Chinese
function dur(s) {                                                             // panel_rules.dur
  return s.replace(/^(\d+) h (\d+) min$/, '$1 小时 $2 分').replace(/^(\d+) min (\d+) s$/, '$1 分 $2 秒').replace(/^(\d+) s$/, '$1 秒');
}

const EXACT = {
  // what the robots are doing (model.stage, panel_rules SEARCH_TEXT and RobotJudge)
  'Emergency stop': '急停', 'Light into the fibre': '光进光纤', 'Alignment': '光瞳对准', 'Tracking': '跟踪中', 'Setting up': '准备中',
  'Searching': '螺旋搜索中', 'Search paused': '搜索暂停了', 'Checking a spot': '核对光斑', 'Centring the star': '把星挪到目标点',
  'Star found': '找到星了', 'Holding the star': '保持住星', 'No star found': '没找到星', 'Search failed': '搜索失败',
  'Moving one step': '挪一步', 'Search stopped': '搜索停了', 'Idle': '空闲',
  'Connecting': '连接中', 'No reply': '没回话', 'Control is off': '控制没开', 'Control stuck': '控制卡住了',
  'Still turning': '还在转', 'Tracking, old image': '跟踪中，星图旧了', 'On the star': '对准星了', 'Tracking, behind': '跟踪中，落后',
  'Slewing': '盲转中', 'Ready': '就绪', 'Centroiding': '质心模式', 'Error': '出错', 'Levelling': '调平中', 'Moving': '在动',
  'Not tracking': '没在跟踪', 'Lost': '跟丢了', 'In repair': '送修中',
  'never connected': '从没连上', 'control loop not started': '控制循环没开', 'control loop has stopped': '控制循环停了',
  'no new star image yet': '还没有新星图', 'solved just now': '刚解出星图', 'solver off, robot still on': '解星图停了，机器人还在动',
  'blind slew': '盲转', 'state just changed': '状态刚变', 'waiting for a star image': '等星图', 'tracking state is ERROR': '跟踪状态是 ERROR',
  'not tracking a star': '没在跟星', 'standing still': '停着', 'stopped tracking': '停止跟踪了',
  'solving, but not tracking': '在解星图，但没在跟踪', 'gain is 0, it cannot move': '增益是 0，动不了', 'drifting off the star': '在偏离星',
  // the panel and the emergency stop
  'Panel not running': '面板没开', 'Panel not running: the emergency stop is not at hand': '面板没开：急停不在手边',
  'Emergency stop pressed': '急停按下了', 'Panel running, emergency stop not pressed': '面板开着，急停没按', 'The panel is not running': '面板没开',
  'stopping': '正在停', 'holding': '停了，正在核对', 'stopped': '停住了', 'failed': '没停住', 'idle': '空闲',
  // places, alignment, search, cameras
  'LEDs not updating': '灯没更新', 'carried? waiting for the LEDs': '被搬动了？等灯', 'search program not answering': '搜索程序没回话',
  'no star': '没有星', 'recording switched off in the config': '配置里关掉了记录',
  'no reply': '没回话', 'command not allowed': '命令不允许', 'no picture': '没有画面', 'picture could not be read': '画面读不出来',
  'starting': '启动中', 'Camera not running!': '相机没在拍', 'Camera Not Connected!': '相机没连上', 'Camera Waiting': '相机等待中',
  'Camera Not Connected or Currently Connecting!': '相机没连上，或者正在连接',
  'Sinistra star tracker': 'Sinistra 星敏感器', 'Dextra star tracker': 'Dextra 星敏感器', 'Navis star tracker': 'Navis 星敏感器',
  'Navis camera on Sinistra': '粗测量：看 Sinistra', 'Navis camera on Dextra': '粗测量：看 Dextra',
  'Fibre camera': '光纤相机', 'Science camera': '科学相机',
  // the card of a star (checks.py)
  'below the horizon': '在地平线以下', 'Tracking from this window is on': '可以从这个窗口跟踪',
  'Tracking from this window is off: switch it on in the Robots panel': '这个窗口的跟踪开关关着：在「机器人」面板里打开',
  'Can be tracked for hours': '还能跟踪好几个小时',
  'Target server not answering: cannot tell which star the robots track now': '目标服务器没回话：看不出机器人现在跟的是哪颗星',
  'Already the target': '已经是目标了', 'Nothing else running': '没有别的在运行',
  'the spiral search': '螺旋搜索', 'alignment (the state machine does not answer)': '光瞳对准（状态机没回话）',
  'move to a distance (the state machine does not answer)': '走到指定距离（状态机没回话）',
  'the spiral search (the search program does not answer)': '螺旋搜索（搜索程序没回话）',
  'no recent reading': '最近没有读数', 'the state machine does not answer': '状态机没回话',
  'Batteries and motor power read and fine': '电池和电机电源都读到了，正常',
  'el_dir fits the side each tube leans to': 'el_dir 和每台镜筒倒的方向一致',
  'Every robot stays within its tilt limit all the way': '一路上每台都不超过倾角上限',
  'Another tracking command is running': '已经有一个跟踪命令在运行',
  'the present star': '现在这颗星', 'this star': '这颗星', 'the deputies': '副星',
  // the command program (view_command.py)
  'tracking was switched off': '跟踪开关被关掉了',
  'Another command from this window is still running': '这个窗口的另一个命令还在运行',
  "The old star's stop could not confirm that the robots stand: nothing new started": '停原来那颗星时，没能确认机器人停住了：没有启动新的',
  'Started': '开始了', 'Stopped': '停了', 'Stopped.': '已停止。', 'refused': '被拒绝了', 'The command program does not answer.': '命令程序没回话。',
  'star_to_fibre.py stop could not confirm every robot stands: look': 'star_to_fibre.py stop 没能确认每台都停住了：去看一下',
  'checking': '检查', 'stopping the old star': '停掉原来那颗星',
  'stopped from the window': '在窗口里按了停止', 'emergency stop pressed': '按了急停', 'the panel stopped running': '面板停了',
  'ended by the emergency stop': '急停结束了它',
  // the Robots panel: Stop of one robot and the jog (view_command.py, 2026-12-20)
  'bad robot': '机器人名字不对', 'bad jog': '点动的参数不对', 'Released': '松手了', 'Not connected': '没连上',
  'Jog from this window is off: switch it on in the Robots panel': '这个窗口的点动开关关着：在「机器人」面板里打开',
  'No jog: the addresses of the robots cannot be read': '不能点动：读不到机器人的地址',
  'No jog: no robot or no speed for it in the config': '不能点动：配置里没有能点动的机器人或速度',
  'Another jog is still on': '另一个点动还没结束', 'emergency stop': '急停', 'Stop pressed': '按了停', 'Track pressed': '按了跟踪',
  'the command program is closing': '命令程序正在关闭', 'not confirmed yet': '还没确认',
  // the two safety switches of the Robots panel (view_command.py /switch, 2026-12-21)
  'Switched on': '打开了', 'Switched off': '关掉了', 'Not confirmed': '没确认', 'bad switch': '开关的参数不对',
  'Jog switched off': '点动开关关掉了',
  // the baseline box
  'not a number': '不是数字', '0.5 to 2.5 m': '要在 0.5 到 2.5 米之间',
  // the baseline limits (view_command.py /limits and the jog, 2026-12-21)
  'Limits: 0.5 to 2.5 m, the smaller first': '限位：0.5 到 2.5 米，小的在前',
  'The state machine does not answer': '状态机不回话', "The state machine's address cannot be read": '读不到状态机的地址',
  'Set': '设好了',
  'give two distances in mm.': '要给两个距离（毫米）。', 'the limits must be between 500 and 2500 mm.': '限位要在 500 到 2500 毫米之间。',
  'the largest distance must be at least 20 mm more than the smallest.': '大的距离要比小的至少多 20 毫米。',
};

const PAT = [
  // the baseline limits (2026-12-21): the jog stopped or refused (view_command.py), the state machine refusing a value
  [/^(\S+) is (\S+) m from Navis: (closer|further) than its baseline limits \((\S+)-(\S+) m, its board\)(: jog it the other way)?$/,
    m => `${m[1]} 离 Navis ${m[2]} 米，${m[3] === 'closer' ? '太近' : '太远'}，超出限位 ${m[4]}–${m[5]} 米（它的板子）${m[6] ? '：往反方向点动' : ''}`],
  [/^Not set: could not write (.+) \((.*)\)\.$/, m => `没设上：写不了 ${m[1]}（${m[2]}）。`],
  [/^Not set: (.*)$/, m => `没设上：${tr(m[1])}`],
  [/^Moving (\S+) to (\S+) mm$/, m => `把 ${m[1]} 挪到 ${m[2]} mm`],
  [/^\{"error": ?"(.*)"\}$/, m => `服务器回了错误：${m[1]}`],               // a camera server's raw error
  [/^Camera Running/, () => '相机在拍'],
  [/^SIMULATED SKY on (.+)$/, m => `${m[1]} 上开着模拟天空`],
  [/^Target server not answering for (\d+) s: the target shown may be old$/, m => `目标服务器 ${m[1]} 秒没回话：显示的目标可能是旧的`],
  [/^(\S+) leans to its (left|right), but el_dir says (left|right): the elevation would turn the wrong way$/,
    m => `${m[1]} 的镜筒倒向它的${LR[m[2]]}边，但 el_dir 说是${LR[m[3]]}边：俯仰会往反方向转`],
  [/^(\S+): step counts went back to 0 \(motor board restarted\); its place is an estimate$/, m => `${m[1]}：步数回到了 0（电机板重启过）；位置是推算的`],
  [/^EMERGENCY STOP (\S*): (.+)$/, m => `急停 ${m[1]}：${tr(m[2])}`],
  [/^less than (\S+) GB free on the disk: recording stopped$/, m => `硬盘剩下不到 ${m[1]} GB：停止记录`],
  [/^(\S+): no reply$/, m => `${m[1]}：没回话`],
  [/^no new data for (.+)$/, m => `${dur(m[1])}没有新数据`],
  [/^solved (.+) ago$/, m => `${dur(m[1])}前解出星图`],
  [/^not solved for (.+)$/, m => `${dur(m[1])}没解出星图`],
  [/^roll (-?\d+)″, pitch (-?\d+)″$/, m => `横滚 ${m[1]}″，俯仰 ${m[2]}″`],
  [/^distance measured; direction from Navis's (typed-in|carried|estimated) heading$/,
    m => `距离是测的；方向按 Navis 的朝向（${{ 'typed-in': '手填的', carried: '按步数推算的', estimated: '估计的' }[m[1]]}）`],
  // the card
  [/^lower than (\d+)° \(Navis tilts at most (\d+)°; tracking needs (\d+)°\)$/, m => `低于 ${m[1]}°（Navis 最多倒 ${m[2]}°；跟踪要求高度 ${m[3]}° 以上）`],
  [/^(\S+): pointing unknown$/, m => `${m[1]}：不知道指向哪里`],
  [/^(\S+) turns ([+-]?\d+)°, then tilts ([+-]?\d+)°$/, m => `${m[1]} 转 ${m[2]}°，再倒 ${m[3]}°`],
  [/^Fresh readings from (.+)$/, m => `${names(m[1])} 的读数是新的`],
  [/^No fresh reading from (.+)$/, m => `${names(m[1])} 没有新读数`],
  [/^(TEST|REPLAY|LIVE): no tracking from here$/, m => `${MODE[m[1]]}：这里不能跟踪`],
  [/^Out of reach: (.+)$/, m => `够不着：${tr(m[1])}`],
  [/^Can be tracked for (\d+) min$/, m => `还能跟踪 ${m[1]} 分钟`],
  [/^Only (\d+) min left above (\d+)°$/, m => `在 ${m[2]}° 以上只剩 ${m[1]} 分钟`],
  [/^(\S+): pointing unknown; star_to_fibre\.py looks first and refuses more than (\d+)°$/,
    m => `${m[1]}：不知道指向；star_to_fibre.py 会先看，要转超过 ${m[2]}° 就拒绝`],
  [/^(\S+) turns (\d+)° \(at most (\d+)°\)$/, m => `${m[1]} 要转 ${m[2]}°（最多 ${m[3]}°）`],
  [/^Switching from (.+?): pointing of (.+) unknown, so the turn cannot be told \(up to 3° allowed\)$/,
    m => `从${sp(tr(m[1]))}换过来：不知道 ${names(m[2])} 的指向，算不出要转多少（最多允许 3°）`],
  [/^Switching from (.+?): turn ([\d.]+)° \(up to 3° allowed\)$/, m => `从${sp(tr(m[1]))}换过来：转 ${m[2]}°（最多允许 3°）`],
  [/^Switching from (.+?) needs (\d+)°: more than 3° needs the formation turn, not built yet\. Stop, move (.+) to the new box, then track$/,
    m => `从${sp(tr(m[1]))}换过来要转 ${m[2]}°：超过 3° 要整队一起转，这个还没做。先停下，把${sp(names(m[3]))}挪到新的方框里，再跟踪`],
  [/^Running now: (.+)$/, m => `正在运行：${m[1].split(', ').map(tr).join('、')}`],
  [/^alignment of (\S+)$/, m => `${m[1]} 的光瞳对准`],
  [/^moving (\S+) to a distance$/, m => `把 ${m[1]} 挪到指定距离`],
  [/^Cannot tell whether these run: (.+)$/, m => `看不出这些有没有在运行：${m[1].split('; ').map(tr).join('；')}`],
  [/^alignment of (\S+) \(its state unknown\)$/, m => `${m[1]} 的光瞳对准（状态不知道）`],
  [/^(\S+) battery CRITICAL$/, m => `${m[1]} 电池电量危险`],
  [/^(\S+) battery low$/, m => `${m[1]} 电池电量偏低`],
  [/^(\S+) battery unknown \(([^()]+)\)$/, m => `${m[1]} 电池电量不知道（${tr(m[2])}）`],
  [/^(\S+) motor power (HIGH|OVER|OFF)$/, m => `${m[1]} ${{ HIGH: '电机电流偏高', OVER: '电机电流超限', OFF: '电机没通电' }[m[2]]}`],
  [/^(\S+) motor power unknown \(([^()]+)\)$/, m => `${m[1]} 电机电源情况不知道（${tr(m[2])}）`],
  [/^(.+): change the battery soon$/, m => `${tr(m[1])}：尽快换电池`],
  [/^(.+): el_dir does not fit the side the tube leans to: the elevation would turn the wrong way$/,
    m => `${names(m[1])}：el_dir 和镜筒倒的方向对不上，俯仰会往反方向转`],
  [/^(.+): el_dir not reported \(robot control\)$/, m => `${names(m[1])}：机器人控制没报 el_dir`],
  [/^el_dir fits the side each tube leans to \((.+): side from el_dir, no star image yet\)$/,
    m => `el_dir 和每台镜筒倒的方向一致（${names(m[1])}：倒向是按 el_dir 推的，还没从星图看到）`],
  [/^(.+): lean side not seen in a star image yet; star_to_fibre\.py stops if the tilt goes the wrong way$/,
    m => `${names(m[1])}：还没从星图看到镜筒倒向哪边；俯仰往反方向走的话，star_to_fibre.py 会停下`],
  [/^(\S+) would tilt (\d+)° \(at most (\d+)°\)$/, m => `${m[1]} 要倒 ${m[2]}°（最多 ${m[3]}°）`],
  [/^(\S+): place unknown, cannot tell whether its LEDs stay in view$/, m => `${m[1]}：位置不知道，看不出它的灯会不会留在画面里`],
  [/^(\S+) stays (\d+)° from the camera axis after Navis turns$/, m => `Navis 转过去以后，${m[1]} 离相机轴 ${m[2]}°`],
  [/^(\S+) would be (\d+)° off the camera axis after Navis turns \(at most (\d+)°\): the run will wait for you to move it into its box$/,
    m => `Navis 转过去以后，${m[1]} 会偏离相机轴 ${m[2]}°（最多 ${m[3]}°）：程序会等你把它挪进框里`],
  [/^This stops tracking (.+?)\. Alignment, search and injection start again from the beginning\. Then track (.+)\.$/,
    m => `这会停止跟踪 ${tr(m[1])}。光瞳对准、搜索和注入都要从头再来。然后跟踪 ${tr(m[2])}。`],
  [/^Track (.+)\.$/, m => `跟踪 ${tr(m[1])}。`],
  // the command program
  [/^The state program does not answer the checks \((.+)\)$/, m => `状态程序没回答检查（${m[1]}）`],
  [/^The state program runs in (\S+) mode, not (\S+)$/, m => `状态程序在 ${m[1]} 模式，不是 ${m[2]}`],
  [/^Not allowed: (.+)$/, m => `不允许：${tr(m[1])}`],
  [/^Not started: (.+) while it was being prepared$/, m => `没启动：准备的时候${tr(m[1])}`],
  // the Robots panel (2026-12-20)
  [/^Stopped (\S+)$/, m => `${m[1]} 停了`],
  [/^(\S+) stopped from the window$/, m => `在窗口里按了停 ${m[1]}`],
  [/^(\S+)'s robot control does not answer$/, m => `${m[1]} 的机器人控制不回话`],
  [/^(\S+)'s robot control did not answer the jog command$/, m => `${m[1]} 的机器人控制没回答点动命令`],
  [/^(\S+) is levelling or turning to its star: wait until it tracks$/, m => `${m[1]} 正在调平或转向星：等它开始跟踪`],
  [/^(\S+) is in ROBOT_TRACK but not in the closed loop$/, m => `${m[1]} 处于 ROBOT_TRACK，但不在闭环里`],
  [/^(\S+)'s control loop is idle: Track starts it$/, m => `${m[1]} 的控制循环空闲：按跟踪会启动它`],
  [/^(\S+) is in (\S+|state \S+): it cannot be jogged now$/, m => `${m[1]} 处于 ${m[2].replace('state ', '状态 ')}：现在不能点动`],
  [/^(\S+): the link to its motor board is not ok$/, m => `${m[1]} 和电机板的连接不正常`],
  [/^Pupil alignment is moving (\S+)$/, m => `光瞳对准正在挪动 ${m[1]}`],
  [/^(\S+) is being moved to a distance$/, m => `${m[1]} 正在走到指定距离`],
  [/^(\S+) does not say how high it is$/, m => `${m[1]} 没说它有多高`],
  [/^(\S+) is at the top \((\d+) mm\)$/, m => `${m[1]} 已经升到顶了（${m[2]} mm）`],
  [/^no keep-alive from the page for ([\d.]+) s$/, m => `页面 ${m[1]} 秒没续期`],
  [/^held for ([\d.]+) s: press again$/, m => `按住满 ${m[1]} 秒了：要接着挪就再按一次`],
  [/^(\S+) stopped tracking$/, m => `${m[1]} 停止跟踪了`],
  [/^(\S+)'s state changed$/, m => `${m[1]} 的状态变了`],
  [/^Could not confirm that (\S+) stopped: look at it$/, m => `没能确认 ${m[1]} 停住了：去看一下`],
];

export function tr(s) {
  if (lang !== 'zh' || s === null || s === undefined || s === '') return s;
  s = String(s);
  if (EXACT[s] !== undefined) return EXACT[s];
  for (const [re, f] of PAT) { const m = s.match(re); if (m) return f(m); }
  if (s.includes('; ')) return s.split('; ').map(tr).join('；');     // a list made with "; ".join
  return s;
}

// for tests/test_lang.py: is this text from the programs one tr() knows?
export function known(s) {
  if (!s) return true;
  if (EXACT[s] !== undefined || PAT.some(([re]) => re.test(s))) return true;
  return s.includes('; ') && s.split('; ').every(known);
}
