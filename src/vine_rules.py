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
STRATEGIES['highscore']='高分稳过（试验）'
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
    moon_feather:bool=False

    def score(self,name,hand,slots=(),*,extras=0):
        chips,mult=self.levels.get(name,BASE[name])
        inf=self.informants
        marks=self.marks
        if not inf:
            if not marks:
                for c in hand:
                    chips+=POINTS[c[0]]
                return int(chips*mult)
            for j,c in enumerate(hand):
                mark=marks.get(slots[j],marks.get(c)) if slots else marks.get(c)
                chips+=POINTS[c[0]]
                if mark=='quill':mult+=4
                elif mark=='gift':mult*=2
            return int(chips*mult)
        inf_set=set(inf)
        has_even='even' in inf_set
        has_odd='odd' in inf_set
        has_encore='encore' in inf_set
        has_even_mult='even_mult' in inf_set
        has_debut='debut' in inf_set
        has_elite='elite' in inf_set
        has_coronation='coronation' in inf_set
        has_heir='heir' in inf_set
        suit_mult={s for s,k in SUIT_BONUS.items() if k in inf_set}
        for j,c in enumerate(hand):
            mark=(marks.get(slots[j],marks.get(c)) if slots else marks.get(c)) if marks else None
            r=c[0]
            face=r in 'JQK'
            repeat=((has_even and r in '2468T') or
                    (has_odd and r in 'A9753') or
                    (has_encore and face))
            pt=POINTS[r]
            sb=c[1] in suit_mult
            em=has_even_mult and r in '2468T'
            co=has_coronation and r in 'KQ'
            for _ in range(1+int(repeat)):
                chips+=pt
                if sb:mult+=3
                if em:mult+=4
                if has_debut and face:mult+=6
                if has_elite and face:chips+=30
                if co:mult*=2
                if mark=='quill':mult+=4
                elif mark=='gift':mult*=2
            # 储君之冠 counts unmarked cards, not each extra scoring trigger.
            if has_heir and not mark:
                chips+=3
                mult+=2
        # Slots can be moved. Additive and multiplicative effects are kept
        # separate so a different slot order cannot change the estimate.
        if 'orphan' in inf_set:mult+=4*(self.unscored+extras)
        if 'discard_child' in inf_set:chips+=20*extras
        extra=1.0
        for effect in inf:
            if effect=='crown' and name in ('三方','三二互证','四家族'):chips+=80
            elif effect=='chain' and name in ('连环','族中秘闻'):chips+=60
            elif effect=='blood' and name in ('同族','族中秘闻'):chips+=60
            elif effect=='flush_mult' and (
                    name in ('同族','族中秘闻') or
                    # Repeated faces are possible after suit conversion. The
                    # page still calls this 三二互证, with a separate flush bonus.
                    name=='三二互证' and len(hand)==5 and len({c[1] for c in hand})==1):
                mult+=10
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
            elif effect=='partners':mult+=3*len(inf)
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


def _unseen(cards,seen,moon_feather=False):
    if not moon_feather:return [c for c in DECK if c not in cards and c not in seen]
    # Seen includes the current hand. A suit conversion may leave three
    # identical faces, so the default 2+2 split is only an estimate. Never
    # sample more copies than the four cards of that rank can still provide.
    known=Counter(seen)|Counter(cards)
    remaining=[]
    for rank in RANKS:
        left=4-known[rank+'Y']-known[rank+'G']
        for suit in 'YG':
            face=rank+suit
            copies=max(0,min(left,2-known[face]))
            remaining.extend([face]*copies)
    return remaining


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
    if not cards or any(len(c)!=2 or c[0] not in RANKS or c[1] not in SUITS for c in cards):
        raise ValueError('牌面不完整或花色无效')
    alliance='alliance' in rules.informants
    score_fn=rules.score
    best_key=None
    best_name=None
    best_idx=None
    best_sc=-1
    for name,idx in _groups(cards,alliance):
        sc=score_fn(name,[cards[i] for i in idx],idx)
        if sc>best_sc:
            best_sc=sc
            best_key=(len(idx),idx)
            best_name=name
            best_idx=idx
        elif sc==best_sc:
            key=(len(idx),idx)
            if best_key is None or key<best_key:
                best_key=key
                best_name=name
                best_idx=idx
    return Choice(best_name,best_idx,best_sc)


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
    deck=_unseen(cards,seen,rules.moon_feather)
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
    available={card[0] for card in _unseen(cards,seen,rules.moon_feather)}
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
            if rank not in available:continue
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
    unseen=Counter(_family(c,alliance) for c in _unseen(cards,seen,rules.moon_feather))
    draws=[]
    for suit,ids in groups.items():
        if not 3<=len(ids)<5 or unseen[suit]<5-len(ids):continue
        drop=_drop(cards,ids)
        if not 1<=len(drop)<=5:continue
        value=rules.score('同族',[cards[i] for i in ids],ids)
        draws.append((len(ids),unseen[suit],value,suit,drop))
    return [Choice('弃牌',drop,0,f'留{n}张{SUIT_NAMES[suit]}，追同族')
            for n,_,_,suit,drop in sorted(draws,reverse=True)]


def _samples(cards,seen,count=24,*,moon_feather=False):
    deck=_unseen(cards,seen,moon_feather)
    # Cover each possible first card evenly without repeating the same
    # adjacent cards in every draw. Every candidate sees these same decks.
    rng=Random(0)
    if not deck:return []
    samples=[]
    while len(samples)<count:
        rng.shuffle(deck)
        for idx,first in enumerate(deck[:count-len(samples)]):
            rest=deck[:idx]+deck[idx+1:]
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


def _cycle(cards,slots,rules):
    """Play spare cards together. Infer exactly which cards score."""
    slots=tuple(sorted(slots))
    ranks=Counter(cards[i][0] for i in slots)
    if len(slots)==5 and pattern([cards[i] for i in slots],'alliance' in rules.informants):
        return None  # already in _choices
    core=tuple(i for i in slots if ranks[cards[i][0]]>1)
    if not core:
        core=(max(slots,key=lambda i:VALUES[cards[i][0]]),)
    if len(core)==len(slots):return None
    name=pattern([cards[i] for i in core])
    if not name:return None
    return Choice(name,slots,rules.score(name,[cards[i] for i in core],core,extras=len(slots)-len(core)))

def _highscore_holds(cards,rules,moves):
    """Generate informant-aware drop candidates (e.g. K/Q for 加冕, 4-card runs, marks)."""
    inf=set(rules.informants)
    alliance='alliance' in inf
    n=len(cards)
    yielded=set()
    def emit(keep):
        keep=tuple(dict.fromkeys(keep))
        if not keep or len(keep)>=n:return None
        drop=_drop(cards,keep[:5])
        if 1<=len(drop)<=5 and drop not in yielded:
            yielded.add(drop)
            return drop
        return None
    # 1. Preserve marked cards (quill/gift)
    if rules.marks:
        marked=[i for i,c in enumerate(cards) if i in rules.marks or c in rules.marks]
        if marked:
            d=emit(marked)
            if d:yield d
    # 2. Face-card / Coronation / Encore holds
    if inf&{'coronation','encore','debut','elite'}:
        kq=[i for i,c in enumerate(cards) if c[0] in 'KQ']
        faces=[i for i,c in enumerate(cards) if c[0] in 'KQJ']
        if kq:
            d=emit(kq)
            if d:yield d
            # Combine K/Q with their strongest suit/family for a K-Q flush
            groups={}
            for i,c in enumerate(cards):
                groups.setdefault(_family(c,alliance),[]).append(i)
            for fam,ids in groups.items():
                fam_kq=[i for i in ids if i in kq]
                if fam_kq and len(ids)>=3:
                    keep=fam_kq+[i for i in ids if i not in fam_kq]
                    d=emit(keep[:4])
                    if d:yield d
        if faces and faces!=kq:
            d=emit(faces)
            if d:yield d
    # 3. Straight draws (open-ended and gutshot) when straight informants are active or always for 4-card runs
    byrank={}
    for i,c in enumerate(cards):
        byrank.setdefault(c[0],[]).append(i)
    def best_rank_slot(r):
        ids=byrank[r]
        if len(ids)==1:return ids[0]
        return max(ids,key=lambda i:(i in rules.marks or cards[i] in rules.marks,
                                     SUIT_BONUS[cards[i][1]] in inf))
    if inf&{'straight_x3','run_mult','chain','rhythm'}:
        for run in RUNS[::-1]:
            ids=[best_rank_slot(r) for r in run if r in byrank]
            if len(ids)>=3:
                d=emit(ids)
                if d:yield d
    else:
        for run in RUNS[::-1]:
            ids=[best_rank_slot(r) for r in run if r in byrank]
            if len(ids)==4:
                d=emit(ids)
                if d:yield d
    # 4. Even / Odd holds
    if inf&{'even','even_mult'}:
        evens=sorted((i for i,c in enumerate(cards) if c[0] in '2468T'),
                     key=lambda i:VALUES[cards[i][0]],reverse=True)
        if len(evens)>=3:
            d=emit(evens[:4])
            if d:yield d
    if 'odd' in inf:
        odds=sorted((i for i,c in enumerate(cards) if c[0] in 'A9753'),
                    key=lambda i:VALUES[cards[i][0]],reverse=True)
        if len(odds)>=3:
            d=emit(odds[:4])
            if d:yield d
    # 5. Trips / Two-pair holds for Full House / Four-of-a-kind
    for m in moves:
        if m.name in ('三方','双发'):
            d=emit(m.picks)
            if d:yield d
            break


def _continue_score(cards,rules,top,gap,left):
    if top.score>=gap or (left==1 and not rules.discards):return top
    inf=set(rules.informants)
    # Under last_stand (x3 on final play), save a huge hand for left==1 when possible.
    if 'last_stand' in inf and left==2 and top.score*3>=gap and len(top.picks)<len(cards):
        spares=[i for i in range(len(cards)) if i not in top.picks]
        if spares:
            if 'orphan' not in inf and len(spares)>=2:
                cyc=_cycle(cards,spares[:5],rules)
                if cyc:return cyc
            weak=min(spares,key=lambda i:VALUES[cards[i][0]])
            return Choice('散证',(weak,),rules.score('散证',[cards[weak]],(weak,)))
    # Dynamic pace check instead of hardcoded 400.
    if left>1 and top.score*left>=gap*1.15 and (len(top.picks)>=4 or top.score*left>=gap*1.35):
        return top
    # Avoid breaking spare (+15 mult when discards>=2) unless we're behind pace.
    if 'spare' in inf and rules.discards==2 and left>1 and top.score*left>=gap*0.9:
        return top
    alliance='alliance' in inf
    keep=None
    # 1. Coronation / Encore: prioritize keeping K/Q (and suited support if flush build)
    if 'coronation' in inf or ('encore' in inf and (inf&{'debut','elite'})):
        targets='KQ' if 'coronation' in inf else 'KQJ'
        key_cards=[i for i,c in enumerate(cards) if c[0] in targets]
        if key_cards:
            groups={}
            for i,c in enumerate(cards):
                groups.setdefault(_family(c,alliance),[]).append(i)
            best_fam=max(groups.values(),key=lambda ids:(
                sum(i in key_cards for i in ids),len(ids),sum(POINTS[cards[i][0]] for i in ids)))
            if len(best_fam)>=3 and any(i in key_cards for i in best_fam):
                keep=list(dict.fromkeys([i for i in key_cards if i in best_fam]+best_fam))[:4]
            else:
                keep=key_cards[:4]
    # 2. Straight build: prioritize 4-card straight draw regardless of gap
    if keep is None and (inf&{'straight_x3','run_mult','chain'}):
        byrank={c[0]:i for i,c in enumerate(cards)}
        for run in RUNS[::-1]:
            ids=[byrank[r] for r in run if r in byrank]
            if len(ids)==4:
                keep=ids
                break
    # 3. Default / Flush / Pair-Triple build
    if keep is None:
        groups={}
        for i,c in enumerate(cards):
            groups.setdefault(_family(c,alliance),[]).append(i)
        best_suit=max(groups.values(),key=lambda ids:(len(ids),sum(POINTS[cards[i][0]] for i in ids)))
        pair_build=bool(inf&{'pair_mult','pairs_plus','twin','crown','triple_mult','two_pair_mult'})
        if pair_build and top.name in ('三方','双发') and len(best_suit)<5:
            keep=top.picks
        elif len(best_suit)>=4:
            keep=best_suit[:4]
        elif top.name in ('三方','双发'):
            keep=top.picks
        else:
            byrank={c[0]:i for i,c in enumerate(cards)}
            for run in RUNS[::-1]:
                ids=[byrank[r] for r in run if r in byrank]
                if len(ids)==4:
                    keep=ids
                    break
            if keep is None:
                keep=best_suit
    drop=_drop(cards,keep)
    if not drop:return top
    if rules.discards:
        if left>=3 and 'orphan' not in inf and not ('spare' in inf and rules.discards<=2):
            cycle=_cycle(cards,drop,rules)
            if cycle and cycle.score>=max(90,gap//(left*6)):return cycle
        return Choice('弃牌',drop,0)
    if 'orphan' not in inf and top.score*left<gap:
        return _cycle(cards,drop,rules) or top
    return top


def _play_out(cards,rules,needed,plays,discards,sample,action,full=False,with_discards=False,highscore=False):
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
        if highscore:
            turn=_continue_score(hand,context,turn,needed-total,left)
        elif full:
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
              save_clues=False,highscore=False,margin=None,progress=None):
    """Compare actions on identical unseen decks. Only the first action is real."""
    deck=_unseen(cards,seen,rules.moon_feather)
    if len(deck)<5:
        return _redraw(cards,rules,moves,needed,plays,discards,seen) if plays==1 and discards else moves[0]
    samples=_samples(cards,seen,192 if highscore else 48 if full else 24,moon_feather=rules.moon_feather)
    if highscore and margin is None:margin=needed+(needed+4)//5
    if not samples:return moves[0]
    options=[] if plays==1 else [moves[0]]
    if draws and plays>1:
        spare=next((m for m in moves if set(m.picks).issubset(draws[0].picks)),None)
        if spare and spare!=moves[0]:options.append(spare)
    drops={d.picks:d for d in draws} if discards else {}
    hs_drops=list(_highscore_holds(cards,rules,moves)) if highscore else []
    if discards:
        for drop in hs_drops:
            drops.setdefault(drop,Choice('弃牌',drop,0,'按知情者构筑保留核心牌'))
        for drop in _discard_options(cards,moves):
            if 1<=len(drop)<=5:
                drops.setdefault(drop,Choice('弃牌',drop,0,'比较补牌后保留高分组合'))
    options.extend(drops.values())
    if full and plays>1:
        if highscore and 'orphan' not in rules.informants:
            for drop in dict.fromkeys([a.picks for a in draws]+hs_drops+list(_discard_options(cards,moves))):
                if drop:
                    cycle=_cycle(cards,drop,rules)
                    if cycle:options.append(cycle)
            # Under last_stand with 2 plays left, also consider cycling cards outside the top hand.
            if 'last_stand' in rules.informants and plays==2:
                spares=tuple(i for i in range(len(cards)) if i not in moves[0].picks)
                if spares:
                    cyc=_cycle(cards,spares[:5],rules)
                    if cyc:options.append(cyc)
                    weak=min(spares,key=lambda i:VALUES[cards[i][0]])
                    options.append(Choice('散证',(weak,),rules.score('散证',[cards[weak]],(weak,))))
        alternatives=(m for m in moves[1:] if m.name in ('同族','连环','族中秘闻'))
        options.extend(list(alternatives)[:4])
        if highscore:
            options.extend(moves[1:4])
            options.append(moves[-1])  # cheap lead for last_stand
        for drop in _discard_options(cards,moves):
            keep=set(range(len(cards)))-set(drop)
            spare=next((m for m in moves if keep.isdisjoint(m.picks)),None)
            if spare:options.append(spare)
    unique={}
    for action in options:unique.setdefault((action.name,action.picks),action)
    options=list(unique.values())
    if full:options=options[:28 if highscore else 16]
    if not options:return moves[0]
    totals={action:[0,0,0,0,0] for action in options}
    rollout_options={"highscore":True} if highscore else {}
    evaluated=0
    try:
        for start in range(0,len(samples),4):
            batch=samples[start:start+4]
            for action in options:
                for sample in batch:
                    if save_clues:
                        # 边沁: unused plays and unused discards both become clues.
                        total,left,dleft=_play_out(cards,rules,needed,plays,discards,sample,
                                                   action,full,with_discards=True,**rollout_options)
                    else:
                        total,left=_play_out(cards,rules,needed,plays,discards,sample,action,full,**rollout_options)
                        dleft=0
                    if total>=needed:
                        totals[action][0]+=1
                        totals[action][1]+=left+dleft
                    totals[action][2]+=min(total,needed)
                    if highscore:
                        totals[action][3]+=int(total>=margin)
                        totals[action][4]+=total
            evaluated+=len(batch)
            if highscore and evaluated in (32,80) and len(options)>3:
                def rank(a):
                    wins,_,points,safe,raw=totals[a]
                    return wins+points/needed*.25,safe,raw
                options=sorted(options,key=rank,reverse=True)[:max(3,len(options)//2)]
            # A slow CPU must not change the highscore decision.
            if highscore:
                if progress:progress(evaluated,len(samples))
            elif deadline is not None and time.monotonic()>=deadline:break
    except Exception:
        if highscore:raise  # Includes cancellation from the progress callback.
        if full:return _forecast(cards,rules,moves,needed,plays,discards,seen,draws,
                                 save_clues=save_clues)
        raise
    if full and evaluated<len(samples):
        return _forecast(cards,rules,moves,needed,plays,discards,seen,draws,
                         save_clues=save_clues)
    def outcome(action):
        wins,remaining,points,safe,raw=totals[action]
        if highscore:
            return wins,safe,points,raw,remaining,action.name!='弃牌'
        return wins,remaining,points,action.name!='弃牌'
    winner=max(options,key=outcome)
    if highscore:
        wins,_,_,safe,_=totals[winner]
        return replace(winner,reason=f'模拟达标 {wins}/{evaluated}，达到回合目标的120% {safe}/{evaluated}')
    return winner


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
                and (top.score*plays>=needed or top.name in ('族中秘闻','同族'))):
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


def _redraw_dominated(rules,current,needed,stamps):
    """Only skip a final draw when even an optimistic replacement cannot help."""
    if rules.discards!=2 or 'spare' not in rules.informants:return False
    # Restrict the bound to effects monotone in card points and suit count.
    # If any unknown bonus or conversion may change the result, keep drawing.
    supported={'spare','saving','rapport','heir',*SUIT_BONUS.values()}
    if set(rules.informants)-supported or rules.marks or set(stamps)-{'quill'}:return False
    after=replace(rules,discards=1)
    stamped=replace(after,marks={0:'quill',1:'quill'}) if 'quill' in stamps else None
    # Even allow an impossible hand of all aces, all in a bonus suit. One
    # more discard can only lower the 节俭 bonus and cannot restore 穷途之冠.
    suit=next((s for s,effect in SUIT_BONUS.items() if effect in rules.informants),'Y')
    sizes={'散证':1,'成对':2,'三方':3,'双发':4,'四家族':4}
    for name in BASE:
        n=sizes.get(name,5)
        hand=['A'+suit]*n
        if after.score(name,hand)>current:return False
        # The planner can spend a seal only on an immediate winning play.
        if stamped and n>=2 and stamped.score(name,hand,tuple(range(n)))>=needed:return False
    return True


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


def _seal_finish(cards,rules,needed,plays,stamps):
    """A stamp may unlock a multi-play finish even if no hand wins alone."""
    boosted=plays==2 and 'last_stand' in rules.informants
    options=[]
    def check(item,idx,hand,context,kind):
        moves=_choices(hand,context)
        lead=_finish(moves,needed,plays,last_stand=boosted)
        if lead:
            options.append((item,Choice(kind,idx,moves[0].score,'印章后可分手达标')))
    if not rules.marks:
        for item,n in [('quill',2),('gift',1)]:
            if item not in stamps:continue
            for idx in combinations(range(len(cards)),n):
                context=replace(rules,marks={mark_key(cards,i):item for i in idx})
                check(item,idx,cards,context,'印记')
    for item,suit in [('rose','R'),('moon','Y')]:
        if item not in stamps:continue
        turn=transmute(cards,rules,best(cards,rules).score+1,suit)
        if not turn:continue
        hand=list(cards)
        for i in turn.picks:hand[i]=cards[i][0]+suit
        check(item,turn.picks,hand,rules,'转色')
    return max(options,key=lambda opt:opt[1].score,default=None)


def plan(cards,rules,needed,plays,discards,stamps=(),*,strategy='classic',seen=(),
         save_clues=False,round_target=None,progress=None):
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
    highscore=strategy=='highscore'
    # Only the base gap shrinks after scoring. The bonus is 20% of the round.
    if round_target is None:round_target=needed
    margin=needed+(round_target+4)//5 if highscore else needed
    if play.score>=margin:return '',play
    seal_options=[]
    for item,suit in (('rose','R'),('moon','Y')):
        if item not in stamps:continue
        turn=transmute(cards,rules,needed,suit)
        if turn:
            if not highscore:return item,turn
            seal_options.append((item,turn))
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
                option=item,Choice('印记',idx,score)
                if not highscore:return option
                seal_options.append(option)
    if seal_options:
        return max(seal_options,key=lambda option:option[1].score)
    if highscore:
        if play.score>=needed or (plays==1 and not discards):return '',play
        boosted=plays==2 and 'last_stand' in rules.informants
        for target in (margin,needed):
            finish=_finish(moves,target,plays,last_stand=boosted)
            if finish:return '',finish
        if plays>1 and stamps:
            line=_seal_finish(cards,rules,needed,plays,stamps)
            if line:return line
            # When out of discards and behind pace, spend a seal that unlocks a
            # major score jump instead of dying later with unused seals in hand.
            if not discards and play.score*plays<needed:
                floor=max(int(play.score*1.4),needed//plays)
                boosts=[]
                for item,suit in (('rose','R'),('moon','Y')):
                    if item not in stamps:continue
                    turn=transmute(cards,rules,floor,suit)
                    if turn:boosts.append((item,turn))
                if not rules.marks:
                    for item,n in (('quill',2),('gift',1)):
                        if item not in stamps:continue
                        best_mark=None
                        for idx in combinations(range(len(cards)),n):
                            stamped=replace(rules,marks={mark_key(cards,i):item for i in idx})
                            turn=best(cards,stamped)
                            if turn.score>=floor and set(idx)<=set(turn.picks):
                                if best_mark is None or turn.score>best_mark[0]:
                                    best_mark=(turn.score,idx)
                        if best_mark:
                            boosts.append((item,Choice('印记',best_mark[1],best_mark[0],'保底提分用印章')))
                if boosts:
                    return max(boosts,key=lambda opt:opt[1].score)
        return '',_forecast(cards,rules,moves,needed,plays,discards,seen,
                            _flush_draws(cards,rules,seen),full=True,
                            save_clues=save_clues,highscore=True,margin=margin,progress=progress)
    # A four-play finish with singles can cost more than drawing for one big hand.
    horizon=plays if strategy=='classic' or not discards else min(2,plays)
    finish=_finish(moves,needed,horizon,last_stand=plays==2 and 'last_stand' in rules.informants)
    if finish:return '',finish
    if not discards and (strategy=='classic' or plays==1):return '',play
    if (strategy!='classic' and plays==1 and discards==rules.discards
            and _redraw_dominated(rules,play.score,needed,stamps)):
        return '',replace(play,reason='弃牌会失去加成，补牌估分上限不及当前手牌')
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
