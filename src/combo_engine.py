"""ok-nte style combo scripts, resumed one frame at a time.

Upstream runs a script to completion inside one blocking call. oksp decides a
single frame per tick, so a combo is compiled into a flat step list and resumed
by a program counter. ``if_(spend(n), ...)`` keeps the resource-spend trigger:
it arms a watcher, waits at most n seconds for the bar to fall, and runs the
branch only when that fall was observed.

Only whitelisted commands are accepted. Nothing here sends input.
"""
import ast
from typing import NamedTuple

DEFAULT_DROP = 15.
MAX_STEPS = 256
MAX_DEPTH = 4
MAX_SCRIPT = 400


class Cmd(NamedTuple):
    name: str
    params: str
    doc: str
    example: str
    if_capable: bool = False


COMMANDS = (
    Cmd('E','按下秒数，默认0.01','释放技能','E, E(0.5)',True),
    Cmd('Q','按下秒数，默认0.01','释放终结技','Q',True),
    Cmd('until','条件、指令','反复执行指令直到条件成立','until(empty, E), until(spend, E)',False),
    Cmd('holdE','持续时间(s)，必填','长按 E','holdE(1.5)',False),
    Cmd('attack','持续时间(s)，选填','长按普攻','attack, attack(2)',False),
    Cmd('wait','等待时间(s)，必填','停顿','wait(0.5)',False),
    Cmd('switch','槽位 1-4，必填','切到指定槽位','switch(1)',False),
    Cmd('spend','等待窗口(s)、下降百分点、资源槽名，选填','资源条下降','spend, spend(2), spend(2, 10), spend(2, 10, charge)',True),
    Cmd('full','—','反应釜已满','if_(full, switch(1))',True),
    Cmd('empty','—','反应釜为空','if_(empty, switch(1))',True),
    Cmd('if_','条件、一个或多个命令','条件执行','if_(spend(2), switch(1))',False),
    # Slot meter, per character. The reactor is shared by the party; this reads
    # the bar the on-field character carries, such as Cinderella's gold strip.
    Cmd('slot','百分比、资源槽名，选填','资源条低于该百分比','if_(slot(30), switch(1)), if_(slot(20, ammo), E)',True),
    # Raw key holds, the primitives ok-nte exposes as keydown / keyup.
    Cmd('keydown','按键名，必填','按住一个键','keydown(W)',False),
    Cmd('keyup','按键名，必填','松开一个键','keyup(W)',False),
    Cmd('mousedown','—','按住鼠标左键','mousedown',False),
    Cmd('mouseup','—','松开鼠标左键','mouseup',False),
    # Click and hold, with an explicit duration.
    Cmd('l_click','持续秒数，选填','左键点按','l_click, l_click(0.3)',False),
    Cmd('r_click','持续秒数，选填','右键点按','r_click',False),
    Cmd('l_hold','持续秒数，选填','左键长按','l_hold(1.5)',False),
    Cmd('r_hold','持续秒数，选填','右键长按','r_hold(1.0)',False),
    # Movement and the other bound actions.
    Cmd('jump','—','跳跃','jump',False),
    Cmd('walk','方向、持续秒数，必填','移动','walk(W, 0.5)',False),
    Cmd('arc','—','释放弧盘技能','arc',False),
)
BY_NAME={c.name:c for c in COMMANDS}
# One argument at most, and only these commands take a bare value.
MAX_ARG={'E':.8,'Q':.8,'holdE':6.,'attack':20.,'wait':10.,'spend':8.,'until':8.,
         'l_click':3.,'r_click':3.,'l_hold':8.,'r_hold':8.,'walk':8.,'slot':8.}
REQUIRED={'holdE','wait','switch','keydown','keyup','walk'}
# Directions a walk may take, and the key each one holds.
WALK_KEYS={'W':'walk','S':'back','A':'left','D':'right'}
# Keys a script may name in keydown / keyup.
SCRIPT_KEYS=('W','A','S','D','E','Q','F','SHIFT','SPACE','1','2','3','4')
# Bars a script may name, for the characters that carry more than one. 雾宁 has
# ammo marks above and a charge bar below, so a script says which it means.
# Kept as a literal here so the parser stays free of cv2 and numpy.
SLOT_NAMES=('ammo','charge','gauge','lance')


class _Fail(Exception):
    pass


def _num(node,what):
    if isinstance(node,ast.Constant) and type(node.value) in (int,float):
        return float(node.value)
    if isinstance(node,ast.UnaryOp) and isinstance(node.op,ast.USub):
        return -_num(node.operand,what)
    raise _Fail(f'{what}需要数字参数')


def _name(node,what):
    """A bare word argument, such as a key name. Upper-cased for lookup."""
    if isinstance(node,ast.Name):
        return node.id.upper()
    if isinstance(node,ast.Constant) and isinstance(node.value,str):
        return node.value.strip().upper()
    raise _Fail(f'{what}需要一个键名')


def _script_key(node):
    key=str(node.value) if isinstance(node,ast.Constant) and type(node.value) is int else _name(node,'keydown')
    if key not in SCRIPT_KEYS:
        raise _Fail(f'不支持的按键 {key}，可用：'+'、'.join(SCRIPT_KEYS))
    return key


def _slot(node):
    value=_num(node,'switch')
    if not value.is_integer() or not 1<=value<=4:
        raise _Fail('switch 只接受 1 到 4 的槽位')
    return int(value)


def _seconds(node,name,default=None):
    limit=MAX_ARG.get(name,.8)
    if node is None:
        if default is None:raise _Fail(f'{name} 需要一个秒数参数')
        return default
    value=_num(node,name)
    if not 0<=value<=limit:
        raise _Fail(f'{name} 的秒数应在 0 到 {limit:g} 之间')
    return value


def _slot_name(node):
    """An optional bar name, as ``spend(2, 10, charge)``.

    Only the names the readers know are accepted, so a typo fails at compile
    time instead of silently watching a bar that does not exist. Names are
    lower-cased because ``_name`` upper-cases for key lookup.
    """
    name=_name(node,'资源槽').lower()
    if name not in SLOT_NAMES:
        raise _Fail('资源槽名只能是 '+'、'.join(sorted(SLOT_NAMES)))
    return name


def _call(node,depth):
    """Turn one command expression into a step tuple."""
    if isinstance(node,ast.Name):
        name,args=node.id,()
    elif isinstance(node,ast.Call) and isinstance(node.func,ast.Name):
        name,args=node.func.id,node.args
        if node.keywords:raise _Fail(f'{name} 不接受关键字参数')
    else:
        raise _Fail('只允许指令表达式')
    cmd=BY_NAME.get(name)
    if cmd is None:raise _Fail(f'未知指令 {name}')
    if depth>=MAX_DEPTH:raise _Fail('if_ 嵌套过深')
    if name in MAX_ARG and name not in ('spend','until','walk','slot') and len(args)>1:
        raise _Fail(f'{name} 最多接受一个秒数参数')
    if name in ('if_','until'):
        if not args:raise _Fail(f'{name} 需要一个条件')
        condition=_call(args[0],depth+1)
        if condition[0] not in ('key','spend','level','slot'):
            raise _Fail(f'{name} 的条件只能是 E、Q、spend、full、empty 或 slot')
        if condition[0]=='key' and not BY_NAME[condition[1]].if_capable:
            raise _Fail(f'{condition[1]} 不能作为条件')
        branch=tuple(_call(node_,depth+1) for node_ in args[1:])
        if not branch:raise _Fail(f'{name} 至少需要一个目标指令')
        # A bare condition is not a command. It must sit in the condition slot.
        for step in branch:
            if step[0] in ('spend','slot','level'):
                raise _Fail(f'{step[0]} 只能作为条件，不能当指令')
        if name=='until':
            # Repeating a switch or a wait would never end; only keys repeat.
            if len(branch)!=1:raise _Fail('until 只接受一个重复指令')
            if any(s[0] not in ('key','attack','hold','tap') for s in branch):
                raise _Fail('until 里只能放 E、Q、attack、holdE 或 l_click')
            return ('until',condition,branch)
        return ('if',condition,branch)
    if name in ('E','Q'):
        return ('key',name,_seconds(args[0] if args else None,name,0.))
    if name=='holdE':
        return ('hold','holdE',_seconds(args[0] if args else None,name))
    if name=='attack':
        return ('attack',_seconds(args[0] if args else None,name,1.5))
    if name=='wait':
        return ('wait',_seconds(args[0] if args else None,name))
    if name=='switch':
        if len(args)!=1:raise _Fail('switch 需要一个槽位')
        return ('switch',_slot(args[0]))
    if name=='spend':
        window=_seconds(args[0] if args else None,name,2.)
        if not window:raise _Fail('spend 的窗口必须大于 0')
        drop=DEFAULT_DROP
        if len(args)>1:
            drop=_num(args[1],'spend')
            if not 1<=drop<=100:raise _Fail('spend 的下降百分点应在 1 到 100 之间')
        # An optional bar name picks one of several, as 雾宁 has two.
        which=_slot_name(args[2]) if len(args)>2 else None
        if len(args)>3:raise _Fail('spend 最多接受三个参数')
        if depth==0:raise _Fail('spend 只能作为 if_ 的条件')
        return ('spend',window,drop,which)
    if name in ('full','empty'):
        if args:raise _Fail(f'{name} 不接受参数')
        if depth==0:raise _Fail(f'{name} 只能作为 if_ 的条件')
        return ('level',name=='full')
    if name=='slot':
        # A percent of the on-field character's own resource bar. Reading it as
        # a state, not as a fall, keeps it usable without a cast in front.
        limit=_num(args[0],'slot') if args else 30.
        if not 1<=limit<=100:raise _Fail('slot 的百分比应在 1 到 100 之间')
        which=_slot_name(args[1]) if len(args)>1 else None
        if len(args)>2:raise _Fail('slot 最多接受两个参数')
        if depth==0:raise _Fail('slot 只能作为 if_ 的条件')
        return ('slot',limit,which)
    if name in ('keydown','keyup'):
        if len(args)!=1:raise _Fail(f'{name} 需要一个键名')
        return ('keyhold',name,_script_key(args[0]))
    if name in ('mousedown','mouseup'):
        if args:raise _Fail(f'{name} 不接受参数')
        return ('mousehold',name)
    if name in ('l_click','r_click','l_hold','r_hold'):
        default=.01 if name.endswith('click') else 1.5
        return ('tap',name,_seconds(args[0] if args else None,name,default))
    if name=='jump':
        if args:raise _Fail('jump 不接受参数')
        return ('press','jump')
    if name=='arc':
        if args:raise _Fail('arc 不接受参数')
        return ('press','arc')
    if name=='walk':
        if len(args)!=2:raise _Fail('walk 需要方向和秒数，例如 walk(W, 0.5)')
        direction=_name(args[0],'walk')
        if direction not in WALK_KEYS:
            raise _Fail('walk 的方向只能是 W、A、S 或 D')
        return ('walk',WALK_KEYS[direction],_seconds(args[1],'walk'))
    raise _Fail(f'未知指令 {name}')


def _syntax(error):
    line=getattr(error,'lineno',None) or 0
    text=getattr(error,'msg',None) or '语法错误'
    return f'第 {line} 行：{text}'


def compile_combo(text,*,rid=None):
    """Return ``(steps, error)``. Never raises and never sends input."""
    if not isinstance(text,str):return [],'出招表必须是文本'
    text=text.strip()
    if not text:return [],None
    if len(text)>MAX_SCRIPT:return [],f'出招表不能超过 {MAX_SCRIPT} 个字符'
    try:tree=ast.parse(text)
    except SyntaxError as error:return [],_syntax(error)
    except (ValueError,OverflowError,RecursionError):return [],'出招表无法解析'
    if sum(isinstance(n,(ast.Name,ast.Constant)) for n in ast.walk(tree))>MAX_STEPS:
        return [],'指令过多'
    steps=[]
    try:
        for stmt in tree.body:
            if not isinstance(stmt,ast.Expr):
                raise _Fail('只允许指令表达式，不能赋值或定义函数')
            value=stmt.value
            nodes=value.elts if isinstance(value,ast.Tuple) else [value]
            for node in nodes:
                steps.append(_call(node,0))
                if len(steps)>MAX_STEPS:raise _Fail('指令过多')
        if rid is not None:
            from combat_resources import slot_names
            available=slot_names(rid)
            def check(block):
                for step in block:
                    if step[0] not in ('if','until'):continue
                    condition=step[1]
                    if condition[0] in ('slot','spend'):
                        name=condition[-1]
                        if not available:raise _Fail('该角色尚无已校准的资源槽')
                        if name and name not in available:
                            raise _Fail('该角色可用资源槽为 '+'、'.join(available))
                    check(step[2])
            check(steps)
    except _Fail as error:return [],str(error)
    except (OverflowError,ValueError):return [],'数字参数超出范围'
    except RecursionError:return [],'if_ 嵌套过深'
    return steps,None


def validate_combo(text):
    return compile_combo(text)[1] is None


def describe():
    """Rows for the settings help text."""
    return [(c.name,c.params,c.doc,c.example) for c in COMMANDS]
