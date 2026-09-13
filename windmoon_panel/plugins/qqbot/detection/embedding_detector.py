import os
import json
import logging
import numpy as np

logger = logging.getLogger(__name__)


class EmbeddingDetector:
    """基于 bge-base-zh 的中文语义违禁词检测器"""

    MODEL_NAME = "BAAI/bge-base-zh-v1.5"
    MODEL_FILES = (
        "modules.json",
        "config_sentence_transformers.json",
        "sentence_bert_config.json",
        "config.json",
        "model.safetensors",
        "pytorch_model.bin",
        "tokenizer_config.json",
        "tokenizer.json",
        "vocab.txt",
        "special_tokens_map.json",
        "1_Pooling/config.json",
    )

    def __init__(self, threshold=0.70):
        self.threshold = threshold
        self.ref_words = []
        self.ref_embeddings = {}
        self._model = None
        self._fitted = False

    def _get_model(self):
        if self._model is None:
            from huggingface_hub import snapshot_download
            from huggingface_hub.errors import LocalEntryNotFoundError
            from sentence_transformers import SentenceTransformer

            try:
                model_path = snapshot_download(
                    repo_id=self.MODEL_NAME,
                    allow_patterns=list(self.MODEL_FILES),
                    local_files_only=True,
                )
            except LocalEntryNotFoundError:
                model_path = snapshot_download(
                    repo_id=self.MODEL_NAME,
                    allow_patterns=list(self.MODEL_FILES),
                )
            self._model = SentenceTransformer(
                model_path,
                local_files_only=True,
            )
        return self._model

    def encode(self, texts):
        model = self._get_model()
        return model.encode(texts, normalize_embeddings=True)

    def warmup(self):
        """启动期预加载模型（幂等），避免首次 check() 时同步下载/加载卡住调用方。"""
        try:
            self._get_model()
        except Exception as e:
            logger.warning(f"EmbeddingDetector.warmup 预加载模型失败: {e}")

    def add_word(self, word):
        self.ref_words.append(word)

    def fit(self):
        if not self.ref_words:
            return
        self.ref_embeddings = {}
        for w in self.ref_words:
            variants = self._augment(w)
            embs = self.encode(variants)
            centroid = np.mean(embs, axis=0)
            norm = np.linalg.norm(centroid)
            if norm > 0:
                centroid = centroid / norm
            self.ref_embeddings[w] = centroid
        self._fitted = True

    @staticmethod
    def _augment(word):
        variants = [word]
        if len(word) >= 2:
            variants.append("想" + word)
            variants.append("我要" + word)
            variants.append(word + "吗")
        return variants

    def check(self, text):
        if not self._fitted or not self.ref_embeddings:
            return False, []
        hits = []
        # 子串匹配（直接包含）—— 廉价且不依赖模型，放在 try 外，
        # 保证即使语义检测异常也不漏掉精确命中；同时跳过空串避免 "" in text 恒真
        text_upper = text.upper()
        for w in self.ref_words:
            if w and w.upper() in text_upper:
                hits.append({"word": w, "similarity": 1.0})
        # 语义匹配（embedding 余弦相似度）
        try:
            query_emb = self.encode([text])[0]
            for w, ref_emb in self.ref_embeddings.items():
                if any(h["word"] == w for h in hits):
                    continue
                sim = float(np.dot(query_emb, ref_emb))
                if sim >= self.threshold:
                    hits.append({"word": w, "similarity": round(sim, 4)})
        except Exception as e:
            # 不能静默放行：记录日志，并保守回退到已命中的子串结果
            logger.warning(f"EmbeddingDetector.check 语义检测异常，回退到子串匹配结果: {e}", exc_info=True)
        hits.sort(key=lambda x: x["similarity"], reverse=True)
        return len(hits) > 0, hits

    def feedback(self, text, word, result):
        if not self._fitted:
            return
        try:
            query_emb = self.encode([text])[0]
            if result == "FP" and word in self.ref_embeddings:
                ref = self.ref_embeddings[word]
                sim = float(np.dot(query_emb, ref))
                if sim > 0:
                    direction = ref - query_emb * sim
                    norm = np.linalg.norm(direction)
                    if norm > 0:
                        self.ref_embeddings[word] = direction / norm
            elif result == "FN" and word in self.ref_embeddings:
                ref = self.ref_embeddings[word]
                blend = 0.7 * ref + 0.3 * query_emb
                norm = np.linalg.norm(blend)
                if norm > 0:
                    self.ref_embeddings[word] = blend / norm
        except Exception:
            pass

    def export_state(self, path):
        state = {
            "threshold": self.threshold,
            "ref_words": self.ref_words,
            "ref_embeddings": {
                w: emb.tolist() for w, emb in self.ref_embeddings.items()
            },
        }
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def import_state(self, path):
        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)
        self.threshold = state.get("threshold", self.threshold)
        self.ref_words = state.get("ref_words", [])
        self.ref_embeddings = {
            w: np.array(emb, dtype=np.float32)
            for w, emb in state.get("ref_embeddings", {}).items()
        }
        self._fitted = bool(self.ref_embeddings)
        return state

    def rebuild(self, words, state_path=None):
        target = list(words)
        if state_path and os.path.exists(state_path):
            try:
                self.import_state(state_path)
                if set(target) == set(self.ref_words):
                    return
            except Exception:
                pass
        self.ref_words = target
        self.fit()

    def __repr__(self):
        return (f"<EmbeddingDetector(bge-zh) threshold={self.threshold} "
                f"words={len(self.ref_words)} fitted={self._fitted}>")
