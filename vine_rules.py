"""红藤秘弈. Compare scoring subsets, with no dependency on a game window."""
from collections import Counter
from dataclasses import dataclass,field,replace
from itertools import combinations,product
from random import Random
import time

RANKS='23456789TJQKA'
SUITS='YBRG'
STRATEGIES={'smart':'综合速通','flush':'同色优先','classic':'原版估分','growth':'孤行成长流（试验）'}
DEFAULT_STRATEGY='flush'
SUIT_NAMES={'Y':'月牙','B':'雪花','R':'蔷薇','G':'羽毛','YR':'月牙和蔷薇','BG':'雪花和羽毛'}
SUIT_BONUS={'Y':'gold_moon','R':'rose_bonus','B':'snow','G':'wind'}
BASE={'族中秘闻':(100,10),'四家族':(80,8),'三二互证':(60,6),'同族':(50,6),
      '连环':(40,4),'三方':(40,3),'双发':(40,2),'成对':(30,2),'散证':(10,1)}
VALUES=dict(zip(RANKS,range(2,15)))
POINTS={r:min(v,10) if r!='A' else 11 for r,v in VALUES.items()}


def mark_key(cards,i):
    # An altered deck can contain identical faces. In that case an imprint
    # belongs to one visible slot, and must be reread when the hand changes.
    return i if cards.count(cards[i])>1 else cards[i]


@dataclass
class Rules:
    levels:dict=field(default_factory=dict)
    informants:tuple=()
    discards:int=0
    marks:dict=field(default_factory=dict)
    rhythm_runs:int=0
    upgrades:int=0
    last_play:bool=False
    unscored:int=0  # confirmed non-scoring cards since buying 孤行之冠

    def score(self,name,hand,slots=(),*,extras=0):
        chips,mult=self.levels.get(name,BASE[name])
        for j,c in enumerate(hand):
            mark=self.marks.get(slots[j],self.marks.get(c)) if slots else self.marks.get(c)
            face=c[0] in 'JQK'
            repeat=(('even' in self.informants and c[0] in '2468T') or
                    ('odd' in self.informants and c[0] in 'A9753') or
                    ('encore' in self.informants and c[0] in 'JQK'))
            for _ in range(1+int(repeat)):
                chips+=POINTS[c[0]]
                if SUIT_BONUS[c[1]] in self.informants:mult+=3
                if 'even_mult' in self.informants and c[0] in '2468T':mult+=4
                if 'debut' in self.informants and face:mult+=6
                if 'elite' in self.informants and face:chips+=30
                if 'coronation' in self.informants and c[0] in 'KQ':mult*=2
                if mark=='quill':mult+=4
                if mark=='gift':mult*=2
            # 储君之冠 counts unmarked cards, not each extra scoring trigger.
            if 'heir' in self.informants and not mark:
                chips+=3
                mult+=2
        # Slots can be moved. Additive and multiplicative effects are kept
        # separate so a different slot order cannot change the estimate.
        if 'orphan' in self.informants:mult+=4*(self.unscored+extras)
        if 'discard_child' in self.informants:chips+=20*extras
        extra=1.0
        for effect in self.informants:
            if effect=='crown' and name in ('三方','三二互证','四家族'):chips+=80
            elif effect=='chain' and name in ('连环','族中秘闻'):chips+=60
            elif effect=='blood' and name in ('同族','族中秘闻'):chips+=60
            elif effect=='gold_moon':mult+=10
            elif effect=='flush_mult' and name in ('同族','族中秘闻'):mult+=10
            elif effect=='pair_mult' and name in ('成对','双发','三方','三二互证','四家族'):mult+=8
            elif effect=='two_pair_mult' and name in ('双发','三二互证'):mult+=10
            elif effect=='spare' and self.discards>=2:mult+=15
            elif effect=='rhythm':
                chips+=15*(self.rhythm_runs+int(name in ('连环','族中秘闻')))
            elif effect=='triple_mult' and name in ('三方','三二互证','四家族'):mult+=12
            elif effect=='run_mult' and name in ('连环','族中秘闻'):mult+=12
            elif effect=='five_mult' and len(hand)==5:mult+=4
            elif effect=='trust':
                # Nine level-one types, plus one level per confirmed upgrade.
                mult+=2*(len(BASE)+self.upgrades)
            elif effect=='saving':chips+=25*self.discards
            elif effect=='partners':mult+=3*len(self.informants)
            elif effect=='love_flush' and name in ('同族','族中秘闻'):extra*=2
            elif effect=='straight_x3' and name in ('连环','族中秘闻'):extra*=3
            elif effect=='last_stand' and self.last_play:extra*=3
            elif effect=='twin' and name in ('成对','双发','三方','三二互证','四家族'):chips+=50
            elif effect=='pairs_plus' and name in ('成对','双发','三方','三二互证','四家族'):mult+=8
            elif effect=='rapport' and name in ('双发','三二互证'):chips+=60
            elif effect=='two_in' and len(hand)==2:mult+=15
            elif effect=='mutual' and len(hand)>=2 and len({c[0] for c in hand})==len(hand):chips+=60
        return int(chips*mult*extra)


@dataclass(frozen=True)
class Choice:
    name:str
    picks:tuple
    score:int
    reason:str=""

    def text(self,cards):
        return '、'.join(f'{i+1}号{cards[i][0].replace("T","10")}' for i in self.picks)


def _family(card,alliance):
    if not alliance:return card[1]
    return 'YR' if card[1] in 'YR' else 'BG'


def pattern(hand,alliance=False):
    # Non-scoring extras never improve a plain hand. Omit them when comparing.
    ranks=[c[0] for c in hand]
    freq=tuple(sorted(Counter(ranks).values(),reverse=True))
    # Under 同盟 two different faces of a rank can count toward one family.
    if len(hand)==5 and (len(freq)==5 or (alliance and len(freq)>=3)):
        values=[VALUES[r] for r in ranks]
        straight=len(freq)==5 and (max(values)-min(values)==4 or set(values)=={14,2,3,4,5})
        flush=len({_family(c,alliance) for c in hand})==1
        if straight and flush:return '族中秘闻'
        if straight:return '连环'
        if flush:return '同族'
    return {(4,):'四家族',(3,2):'三二互证',(3,):'三方',(2,2):'双发',
            (2,):'成对',(1,):'散证'}.get(freq)


RUNS=tuple(RANKS[i:i+5] for i in range(9))+('A2345',)
DECK=tuple(rank+suit for rank in RANKS for suit in SUITS)
FACE_CARDS=frozenset(c for c in DECK if c[0] in 'JQK')


def _groups(cards,alliance=False):
    """Enumerate scoring slots only, including alternate suits of the same rank."""
    ranks={}
    suits={}
    for i,card in enumerate(cards):
        ranks.setdefault(card[0],[]).append(i)
        suits.setdefault(_family(card,alliance),[]).append(i)
        yield '散证',(i,)
    pairs=[]
    triples=[]
    for group in ranks.values():
        for pair in combinations(group,2):
            yield '成对',pair
            pairs.append(pair)
        for triple in combinations(group,3):
            yield '三方',triple
            triples.append(triple)
        for four in combinations(group,4):yield '四家族',four
    for a,b in combinations(pairs,2):
        if cards[a[0]][0]!=cards[b[0]][0]:yield '双发',tuple(sorted(a+b))
    for a in triples:
        for b in pairs:
            if cards[a[0]][0]!=cards[b[0]][0]:yield '三二互证',tuple(sorted(a+b))
    for group in suits.values():
        for idx in combinations(group,5):
            name=pattern([cards[i] for i in idx],alliance)
            if name=='同族':yield name,idx
    for run in RUNS:
        if not set(run).issubset(ranks):continue
        for idx in product(*(ranks[r] for r in run)):
            flush=len({_family(cards[i],alliance) for i in idx})==1
            yield ('族中秘闻' if flush else '连环'),tuple(sorted(idx))


def _choices(cards,rules):
    if not cards or any(len(c)!=2 or c[0] not in RANKS or c[1] not in SUITS for c in cards):
        raise ValueError('牌面不完整或花色无效')
    moves=[Choice(name,idx,rules.score(name,[cards[i] for i in idx],idx))
           for name,idx in _groups(cards,'alliance' in rules.informants)]
    return sorted(moves,key=lambda m:(-m.score,len(m.picks),m.picks))


def best(cards,rules):
    return _choices(cards,rules)[0]


def _finish(moves,needed,plays,*,last_stand=False):
    """Find a line using only the visible cards. Never count a slot twice."""
    masks=[sum(1<<i for i in m.picks) for m in moves]
    if last_stand and plays==2:
        # Order matters. The higher-scoring hand can be worth saving for last.
        for i,first in enumerate(moves):
            for j,second in enumerate(moves):
                if first.score+3*second.score<needed:break
                if not masks[i]&masks[j]:return first
        return None
    def search(start,used,left,gap):
        for i in range(start,len(moves)):
            move=moves[i]
            if move.score*left<gap:break  # Sorted scores give an upper bound only.
            if masks[i]&used:continue
            if move.score>=gap or (left>1 and search(i+1,used|masks[i],left-1,gap-move.score)):
                return move
    return search(0,0,plays,needed)


def _drop(cards,keep):
    """Protect the intended combination even when more than five cards are spare."""
    spare=[i for i in range(len(cards)) if i not in keep]
    if len(spare)>5:
        spare=sorted(spare,key=lambda i:VALUES[cards[i][0]])[:5]
    return tuple(sorted(spare))


def _discard_options(cards,moves):
    """Compare pairs, suit and straight draws, and cards with individual bonuses."""
    singles=[m.picks[0] for m in moves if m.name=='散证']
    def hold(ids):
        indices=list(dict.fromkeys(ids))
        for i in singles:
            if len(indices)>=3:break
            if i not in indices:indices.append(i)
        return _drop(cards,indices[:5])
    yield hold([])
    yield hold(moves[0].picks)
    paired=[i for m in moves if m.name=='成对' for i in m.picks]
    if paired:yield hold(paired)
    for suit in SUITS:
        ids=[i for i in singles if cards[i][1]==suit]
        if len(ids)>=3:yield hold(ids)
    for run in RUNS:
        # Prefer the higher-value copy when more than one suit fits a rank.
        ids={}
        for i in singles:
            if cards[i][0] in run:ids.setdefault(cards[i][0],i)
        if len(ids)>=3:yield hold(ids.values())


def _redraw(cards,rules,moves,needed,plays,discards,seen=()):
    # A reference deck, not a prediction of the actual draw order. Use the same
    # balanced sample for every hold. Each unseen face appears once per draw slot.
    deck=[c for c in DECK if c not in cards and c not in seen]
    if not deck:return moves[0]
    Random(0).shuffle(deck)
    ring=deck+deck[:4]
    samples=[ring[i:i+5] for i in range(len(deck))]
    after=replace(rules,discards=discards-1)
    def quality(drop):
        # A mark on a duplicate face belongs to its original slot only.
        context=replace(after,marks={k:v for k,v in rules.marks.items() if k not in drop})
        hand=list(cards)
        wins=points=0
        for sample in samples:
            for i,c in zip(drop,sample):hand[i]=c
            score=best(hand,context).score
            wins+=score>=needed
            points+=min(needed,score)
        if plays==1 and discards==1:return wins,points
        return points,wins
    choices=[p for p in dict.fromkeys(_discard_options(cards,moves)) if 1<=len(p)<=min(5,len(deck))]
    if not choices:return moves[0]
    value,drop=max((quality(p),p) for p in choices)
    if plays>1:
        # Save redraws for weaker future hands when there are many plays left.
        # On the last play even a low-probability improvement beats a known loss.
        gain=value[0]/len(samples)-moves[0].score
        if gain<=moves[0].score*(plays-1)/discards:return moves[0]
    return Choice('弃牌',drop,0)


def transmute(cards,rules,needed,suit):
    """Find a one-hand finish using at most three conversions, no duplicate faces."""
    alliance='alliance' in rules.informants
    original=best(cards,rules)
    if original.score>=needed:return None
    candidates=[]
    for idx in combinations(range(len(cards)),5):
        change=tuple(i for i in idx if _family(cards[i],alliance)!=_family('_'+suit,alliance))
        if not 1<=len(change)<=3:continue
        new=list(cards)
        for i in change:new[i]=cards[i][0]+suit
        if len(set(new))<len(new):continue
        hand=[new[i] for i in idx]
        name=pattern(hand,alliance)
        if name not in ('同族','族中秘闻'):continue
        score=rules.score(name,hand,idx)
        if score>=needed:
            candidates.append((score,-len(change),change))
    if candidates:
        score,_,idx=max(candidates,key=lambda p:(p[0],p[1]))
        return Choice('转色',idx,score)

def draw_for_seal(cards,rules,needed,suit,seen=()):
    """Keep three suited faces and a kicker if several ranks can finish next draw."""
    after=replace(rules,discards=rules.discards-1)
    candidates=[]
    for keep in combinations(range(len(cards)),4):
        suited=sum(cards[i][1]==suit for i in keep)
        if suited<3:continue
        hand=[cards[i][0]+suit for i in keep]
        if len(set(hand))<4:continue
        # Count distinct winning ranks, without assuming a particular next card.
        scores=[]
        for rank in RANKS:
            if rank+suit in hand:continue
            if all(rank+s in cards or rank+s in seen for s in SUITS):continue
            final=hand+[rank+suit]
            score=after.score(pattern(final),final,keep+(-1,))
            if score>=needed:scores.append(score)
        if len(scores)>=4:
            candidates.append((len(scores),suited,min(scores),keep))
    if candidates:
        keep=max(candidates)[-1]
        return Choice('弃牌',_drop(cards,keep),0)


def _flush_draws(cards,rules,seen):
    '''Candidates sorted by length, next-card outs and retained bonuses.'''
    alliance='alliance' in rules.informants
    groups={}
    for i,c in enumerate(cards):
        groups.setdefault(_family(c,alliance),[]).append(i)
    unseen=Counter(_family(c,alliance) for c in DECK if c not in seen and c not in cards)
    draws=[]
    for suit,ids in groups.items():
        if not 3<=len(ids)<5 or unseen[suit]<5-len(ids):continue
        drop=_drop(cards,ids)
        if not 1<=len(drop)<=5:continue
        value=rules.score('同族',[cards[i] for i in ids],ids)
        draws.append((len(ids),unseen[suit],value,suit,drop))
    return [Choice('弃牌',drop,0,f'留{n}张{SUIT_NAMES[suit]}，追同族')
            for n,_,_,suit,drop in sorted(draws,reverse=True)]


def _samples(cards,seen,count=24):
    deck=[c for c in DECK if c not in cards and c not in seen]
    # Cover each possible first card evenly without repeating the same
    # adjacent cards in every draw. Every candidate sees these same decks.
    rng=Random(0)
    if not deck:return []
    samples=[]
    while len(samples)<count:
        rng.shuffle(deck)
        for first in deck[:count-len(samples)]:
            rest=[c for c in deck if c!=first]
            rng.shuffle(rest)
            samples.append((first,*rest))
    return samples


def _followup(cards,rules,top,gap,left):
    """Cheap continuation for a simulation. Only the real hand gets a full search."""
    if not rules.discards or top.score>=gap:return top
    if left>1 and top.score*left>=gap:return top
    keep=top.picks
    if len(keep)<4:
        suits={}
        for i,c in enumerate(cards):
            suits.setdefault(_family(c,'alliance' in rules.informants),[]).append(i)
        four=[ids for ids in suits.values() if len(ids)==4]
        if four:keep=max(four,key=lambda ids:sum(POINTS[cards[i][0]] for i in ids))
    drop=_drop(cards,keep)
    return Choice('弃牌',drop,0) if drop else top


def _play_out(cards,rules,needed,plays,discards,sample,action,full=False,with_discards=False):
    discard=action.name=='弃牌'
    left=plays-int(not discard)
    context=replace(rules,discards=discards-int(discard),
                    marks={k:v for k,v in rules.marks.items() if k not in action.picks},
                    rhythm_runs=rules.rhythm_runs+int(action.name in ('连环','族中秘闻')),
                    last_play=left==1)
    hand=list(cards)
    total=action.score
    offset=0
    picks=action.picks
    turns=int(not discard)
    while left>0 and (full or turns<min(2,plays)):
        if total>=needed or offset+len(picks)>len(sample):break
        for i in picks:
            hand[i]=sample[offset]
            offset+=1
        turn=best(hand,context)
        if full:
            turn=_followup(hand,context,turn,needed-total,left)
        if full and turn.name=='弃牌':
            context=replace(context,discards=context.discards-1,
                            marks={k:v for k,v in context.marks.items() if k not in turn.picks})
            picks=turn.picks
            continue
        total+=turn.score
        left-=1
        turns+=1
        picks=turn.picks
        context=replace(context,
                        marks={k:v for k,v in context.marks.items() if k not in picks},
                        rhythm_runs=context.rhythm_runs+int(turn.name in ('连环','族中秘闻')),
                        last_play=(left==1))
    return (total,left,context.discards) if with_discards else (total,left)


def _forecast(cards,rules,moves,needed,plays,discards,seen,draws,full=False,deadline=None,
              save_clues=False):
    """Compare actions on identical unseen decks. Only the first action is real."""
    deck=[c for c in DECK if c not in cards and c not in seen]
    if len(deck)<5:
        return _redraw(cards,rules,moves,needed,plays,discards,seen) if plays==1 and discards else moves[0]
    samples=_samples(cards,seen,48 if full else 24)
    if not samples:return moves[0]
    options=[] if plays==1 else [moves[0]]
    if draws and plays>1:
        spare=next((m for m in moves if set(m.picks).issubset(draws[0].picks)),None)
        if spare and spare!=moves[0]:options.append(spare)
    drops={d.picks:d for d in draws} if discards else {}
    if discards:
        for drop in _discard_options(cards,moves):
            if 1<=len(drop)<=5:
                drops.setdefault(drop,Choice('弃牌',drop,0,'比较补牌后保留高分组合'))
    options.extend(drops.values())
    if full and plays>1:
        alternatives=(m for m in moves[1:] if m.name in ('同族','连环','族中秘闻'))
        options.extend(list(alternatives)[:4])
        for drop in _discard_options(cards,moves):
            keep=set(range(len(cards)))-set(drop)
            spare=next((m for m in moves if keep.isdisjoint(m.picks)),None)
            if spare:options.append(spare)
    unique={}
    for action in options:unique.setdefault((action.name,action.picks),action)
    options=list(unique.values())
    if full:options=options[:16]
    if not options:return moves[0]
    totals={action:[0,0,0] for action in options}
    evaluated=0
    try:
        for start in range(0,len(samples),4):
            batch=samples[start:start+4]
            for action in options:
                for sample in batch:
                    if save_clues:
                        # 边沁: unused plays and unused discards both become clues.
                        total,left,dleft=_play_out(cards,rules,needed,plays,discards,sample,
                                                   action,full,with_discards=True)
                    else:
                        total,left=_play_out(cards,rules,needed,plays,discards,sample,action,full)
                        dleft=0
                    if total>=needed:
                        totals[action][0]+=1
                        totals[action][1]+=left+dleft
                    totals[action][2]+=min(total,needed)
            evaluated+=len(batch)
            if deadline is not None and time.monotonic()>=deadline:break
    except Exception:
        if full:return _forecast(cards,rules,moves,needed,plays,discards,seen,draws,
                                 save_clues=save_clues)
        raise
    if full and evaluated<len(samples):
        return _forecast(cards,rules,moves,needed,plays,discards,seen,draws,
                         save_clues=save_clues)
    def outcome(action):
        wins,remaining,points=totals[action]
        return wins,remaining,points,action.name!='弃牌'
    return max(options,key=outcome)


def _quick(cards,rules,moves,needed,plays,discards,seen,strategy,save_clues=False):
    top=moves[0]
    draws=_flush_draws(cards,rules,seen)
    if save_clues:
        # Let the rollout price both unused plays and unused discards instead
        # of applying the generic early-play shortcuts.
        return _forecast(cards,rules,moves,needed,plays,discards,seen,draws,
                         full=True,save_clues=True)
    if plays>1:
        # Keep the last redraw for a difficult finish. Avoid breaking spare's +15.
        if discards==2 and 'spare' in rules.informants:
            return replace(top,reason='保留弃牌次数，先拿分')
        # Saving the final redraw only helps when repeating the current best
        # hand can still reach the target. If even that is short, spend the
        # redraw now while there are still plays left to use the new hand.
        if discards==1 and top.score*plays>=needed:
            return replace(top,reason='保留弃牌次数，先拿分')
        if (discards and draws and top.name in ('族中秘闻','四家族','三二互证','同族','连环')
                and top.score*plays>=needed):
            return replace(top,reason='已有成型高分牌，先拿分')
        if discards and draws and (strategy=='flush' or len(draws[0].picks)==len(cards)-4
                      or top.name=='散证' or top.score<=180):
            return draws[0]
        if discards and not draws and (strategy=='flush' or top.name!='散证'):
            return replace(top,reason='同色不足，先拿分')
    if strategy=='flush' and draws and discards>1 and top.name not in (
            '族中秘闻','四家族','三二互证','同族','连环'):return draws[0]
    return _forecast(cards,rules,moves,needed,plays,discards,seen,draws,
                     full=True)


def growth_choice(cards,rules):
    """Estimate a five-card 散证. The game preview must still confirm it."""
    if 'orphan' not in rules.informants:return None
    alliance='alliance' in rules.informants
    scores=[rules.score('散证',[c],[i],extras=4) for i,c in enumerate(cards)]
    choice=None
    for picks in combinations(range(len(cards)),5):
        hand=[cards[i] for i in picks]
        if len({c[0] for c in hand})<5 or pattern(hand,alliance):continue
        score=max(scores[i] for i in picks)
        if choice is None or score>choice.score:
            choice=Choice('散证',picks,score,'孤行成长 · 预计新增 16 可信度')
    return choice


def plan(cards,rules,needed,plays,discards,stamps=(),*,strategy='classic',seen=(),
         save_clues=False):
    """Use a seal only for an estimated finish. Replan after every actual draw."""
    if strategy not in STRATEGIES:raise ValueError('未知红藤打法')
    if 'last_stand' in rules.informants and rules.last_play!=(plays==1):
        rules=replace(rules,last_play=plays==1)
    if strategy=='growth':
        key,normal=plan(cards,rules,needed,plays,discards,stamps,strategy='smart',
                        seen=seen,save_clues=save_clues)
        growth=growth_choice(cards,rules)
        if key or not growth:return key,normal
        if growth.score>=needed:return '',growth
        # Preserve a known finish and the last redraw when growth cannot win.
        if normal.score>=needed or (plays==1 and discards):return '',normal
        if growth.score*plays>=needed or growth.score>normal.score:return '',growth
        return '',normal
    moves=_choices(cards,rules)
    play=moves[0]
    if play.score>=needed:return '',play
    for item,suit in (('rose','R'),('moon','Y')):
        if item not in stamps:continue
        turn=transmute(cards,rules,needed,suit)
        if turn:return item,turn
    if not rules.marks:
        for item,n in [('quill',2),('gift',1)]:
            if item not in stamps:continue
            plans=[]
            for idx in combinations(range(len(cards)),n):
                stamped=replace(rules,marks={mark_key(cards,i):item for i in idx})
                turn=best(cards,stamped)
                if turn.score>=needed and set(idx)<=set(turn.picks):
                    plans.append((turn.score,idx))
            if plans:
                score,idx=max(plans,key=lambda p:(p[0],sum(POINTS[cards[i][0]] for i in p[1])))
                return item,Choice('印记',idx,score)
    # A four-play finish with singles can cost more than drawing for one big hand.
    horizon=plays if strategy=='classic' or not discards else min(2,plays)
    finish=_finish(moves,needed,horizon,last_stand=plays==2 and 'last_stand' in rules.informants)
    if finish:return '',finish
    if not discards and (strategy=='classic' or plays==1):return '',play
    # Preserve a viable conversion draw before spending one of its suited cards.
    if play.score*2<needed and (strategy=='classic' or plays==1 or discards>1):
        for item,suit in (('rose','R'),('moon','Y')):
            if item in stamps:
                redraw=draw_for_seal(cards,rules,needed,suit,seen)
                if redraw:return '',redraw
    if strategy!='classic':
        return '',_quick(cards,rules,moves,needed,plays,discards,seen,strategy,
                         save_clues=save_clues)
    # The remaining average is only a pace target, never a confirmed finish.
    if plays>1 and play.score>=needed/plays:return '',play
    return '',_redraw(cards,rules,moves,needed,plays,discards,seen)
