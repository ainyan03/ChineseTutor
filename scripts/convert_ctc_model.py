"""wav2vec2 ピンイン CTC (fairseq 生チェックポイント) を weights_only のまま安全に読み、
HF Wav2Vec2ForCTC 形式の safetensors に変換する。
pickle 内の fairseq.data.dictionary.Dictionary はダミー類で受ける（任意コード実行を許可しない）。
usage: python scripts/convert_ctc_model.py <hf_repo_id> <out_dir>"""
import json, os, re, shutil, sys, types
import torch
from huggingface_hub import snapshot_download
from safetensors.torch import save_file


class Dictionary:  # stub for fairseq.data.dictionary.Dictionary
    def __setstate__(self, st):
        self.__dict__.update(st if isinstance(st, dict) else {"state": st})


for name in ["fairseq", "fairseq.data", "fairseq.data.dictionary"]:
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules["fairseq.data.dictionary"].Dictionary = Dictionary
Dictionary.__module__ = "fairseq.data.dictionary"


def load_fairseq(src):
    with torch.serialization.safe_globals([Dictionary]):
        return torch.load(os.path.join(src, "pytorch_model.bin"), map_location="cpu", weights_only=True)


def map_key(k):
    k = k.replace("w2v_encoder.w2v_model.", "")
    rules = [
        (r"^feature_extractor\.conv_layers\.(\d+)\.0\.", r"wav2vec2.feature_extractor.conv_layers.\1.conv."),
        (r"^feature_extractor\.conv_layers\.(\d+)\.2\.1\.", r"wav2vec2.feature_extractor.conv_layers.\1.layer_norm."),
        (r"^post_extract_proj\.", "wav2vec2.feature_projection.projection."),
        (r"^layer_norm\.", "wav2vec2.feature_projection.layer_norm."),
        (r"^encoder\.pos_conv\.0\.bias", "wav2vec2.encoder.pos_conv_embed.conv.bias"),
        (r"^encoder\.pos_conv\.0\.weight_g", "wav2vec2.encoder.pos_conv_embed.conv.parametrizations.weight.original0"),
        (r"^encoder\.pos_conv\.0\.weight_v", "wav2vec2.encoder.pos_conv_embed.conv.parametrizations.weight.original1"),
        (r"^encoder\.layers\.(\d+)\.self_attn\.(\w+)_proj\.", r"wav2vec2.encoder.layers.\1.attention.\2_proj."),
        (r"^encoder\.layers\.(\d+)\.self_attn_layer_norm\.", r"wav2vec2.encoder.layers.\1.layer_norm."),
        (r"^encoder\.layers\.(\d+)\.fc1\.", r"wav2vec2.encoder.layers.\1.feed_forward.intermediate_dense."),
        (r"^encoder\.layers\.(\d+)\.fc2\.", r"wav2vec2.encoder.layers.\1.feed_forward.output_dense."),
        (r"^encoder\.layers\.(\d+)\.final_layer_norm\.", r"wav2vec2.encoder.layers.\1.final_layer_norm."),
        (r"^encoder\.layer_norm\.", "wav2vec2.encoder.layer_norm."),
        (r"^mask_emb$", "wav2vec2.masked_spec_embed"),
        (r"^w2v_encoder\.proj\.", "lm_head."),
    ]
    for pat, rep in rules:
        if re.search(pat, k):
            return re.sub(pat, rep, k)
    return None


def main():
    src = snapshot_download(sys.argv[1])
    dst = sys.argv[2]
    os.makedirs(dst, exist_ok=True)
    sd = load_fairseq(src)
    out, unmapped = {}, []
    for k, v in sd["model"].items():
        nk = map_key(k)
        if nk is None:
            unmapped.append(k)
        else:
            out[nk] = v.contiguous()
    print("mapped", len(out), "unmapped", unmapped)
    save_file(out, os.path.join(dst, "model.safetensors"), metadata={"format": "pt"})
    for f in os.listdir(src):
        if f.endswith(".json"):
            shutil.copy(os.path.join(src, f), dst)
    # 検証: HF モデルに strict ロードできるか
    from transformers import Wav2Vec2Config, Wav2Vec2ForCTC
    cfg = Wav2Vec2Config.from_pretrained(dst)
    m = Wav2Vec2ForCTC(cfg)
    missing, unexpected = m.load_state_dict(out, strict=False)
    print("missing", missing, "unexpected", unexpected)
    print("config: do_stable_layer_norm", cfg.do_stable_layer_norm, "feat_extract_norm", cfg.feat_extract_norm,
          "vocab", cfg.vocab_size)
    # fairseq 辞書の記号順と vocab.json の一致確認
    syms = None
    for v in (sd.get("task_state") or {}).values():
        d = getattr(v, "__dict__", {})
        if "symbols" in d:
            syms = d["symbols"]
    if syms:
        voc = json.load(open(os.path.join(dst, "vocab.json")))
        mism = [(i, s) for i, s in enumerate(syms) if i >= 4 and voc.get(s) != i]
        print("dict symbols", len(syms), "mismatch(>=4)", mism[:10])
    print("ok", dst)


if __name__ == "__main__":
    main()
