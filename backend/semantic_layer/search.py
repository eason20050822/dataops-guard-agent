"""Offline BM25 + cosine retrieval fused by reciprocal rank.

The vector signal is an explicit, sparse character/concept vector. It has no
learned weights or download step. The lexical index, unlike the vector one,
keeps original spellings and uses document-frequency statistics.
"""

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

_CHUNKS = re.compile(r"[a-z]+(?:[-_][a-z0-9]+)*|\d+(?:\.\d+)?|[\u3400-\u9fff]+")
_CONCEPTS = (
    ("实付", "成交额", "支付金额", "销售额", "gmv"),
    ("退款", "退货", "退单", "退回"),
    ("复购", "重复购买", "再次购买", "回购", "二购"),
    ("客户", "顾客", "买家", "人群", "用户"),
    ("渠道", "获客来源", "流量来源"),
    ("地区", "区域", "大区"),
    ("履约", "物流", "送货", "配送", "发货"),
    ("延迟", "超期", "超时", "延误", "晚到"),
    ("归因", "为什么", "原因", "定位", "怎么回事", "下滑"),
    ("环比", "上季", "上个月"),
    ("同比", "去年同期"),
    ("工单", "客服", "售后"),
    ("转化", "下单比例", "转单"),
    ("毛利", "利润"),
)


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().strip()


def terms(text: str) -> list[str]:
    result: list[str] = []
    for chunk in _CHUNKS.findall(normalize(text)):
        if chunk.isascii() or len(chunk) == 1:
            result.append(chunk)
        else:
            result.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
            result.extend(chunk[i : i + 3] for i in range(len(chunk) - 2))
    return result


def vector(text: str) -> dict[str, float]:
    s = normalize(text)
    counts = Counter(terms(s))
    counts.update(c for c in s if "\u3400" <= c <= "\u9fff")
    weights = {key: 1 + math.log(n) for key, n in counts.items()}
    for index, synonyms in enumerate(_CONCEPTS):
        if any(word in s for word in synonyms):
            weights[f"@{index}"] = 3.0
    length = math.sqrt(sum(w * w for w in weights.values())) or 1
    return {key: weight / length for key, weight in weights.items()}


@dataclass(frozen=True)
class Hit:
    key: str
    score: float
    bm25: float
    cosine: float


class HybridIndex:
    """Immutable index. Keys identify metric documents or approved experiences."""

    def __init__(self, documents: dict[str, str]):
        self.tf = {key: Counter(terms(text)) for key, text in documents.items()}
        self.vectors = {key: vector(text) for key, text in documents.items()}
        self.lengths = {key: sum(tf.values()) for key, tf in self.tf.items()}
        n = len(documents)
        self.mean_length = (sum(self.lengths.values()) / max(n, 1)) or 1
        df = Counter(word for tf in self.tf.values() for word in tf)
        self.idf = {word: math.log1p((n - freq + 0.5) / (freq + 0.5)) for word, freq in df.items()}

    def search(self, question: str, k: int = 5) -> list[Hit]:
        query = vector(question)
        tokens = sorted(set(terms(question)).intersection(self.idf))
        lexical, cosine = {}, {}
        for key, tf in self.tf.items():
            norm = 1.5 * (0.25 + 0.75 * self.lengths[key] / self.mean_length)
            lexical[key] = sum(
                self.idf[t] * tf[t] * 2.5 / (tf[t] + norm) for t in tokens if t in tf
            )
            target = self.vectors[key]
            cosine[key] = sum(weight * target.get(t, 0.0) for t, weight in query.items())

        rrf: Counter[str] = Counter()
        for scores in (lexical, cosine):
            positive = [key for key in scores if scores[key] > 0]
            for rank, key in enumerate(sorted(positive, key=lambda x: (-scores[x], x)), 1):
                rrf[key] += 1 / (60 + rank)
        return [
            Hit(key, round(rrf[key], 7), round(lexical[key], 5), round(cosine[key], 5))
            for key in sorted(rrf, key=lambda x: (-rrf[x], -cosine[x], x))[: max(0, k)]
        ]
