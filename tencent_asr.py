import base64, io, json, os, time, wave
from tencentcloud.common import credential
from tencentcloud.common.profile.client_profile import ClientProfile
from tencentcloud.common.profile.http_profile import HttpProfile
from tencentcloud.asr.v20190614 import asr_client, models

# 密钥文件位置：优先环境变量 FENGMI_TENCENT_SECRET，其次脚本同目录的 tencent_secret.json
# 文件内容：{"secretId": "...", "secretKey": "...", "region": "ap-shanghai"}
_cfg_path = os.environ.get(
    "FENGMI_TENCENT_SECRET",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "tencent_secret.json"),
)
_cfg = json.load(open(_cfg_path, encoding="utf-8"))
_cred = credential.Credential(_cfg["secretId"], _cfg["secretKey"])
_hp = HttpProfile()
_hp.endpoint = "asr.tencentcloudapi.com"
_hp.reqTimeout = 12
_cp = ClientProfile()
_cp.httpProfile = _hp
_client = asr_client.AsrClient(_cred, _cfg.get("region", "ap-shanghai"), _cp)


def _wav(pcm):
    bio = io.BytesIO()
    with wave.open(bio, "wb") as o:
        o.setnchannels(1); o.setsampwidth(2); o.setframerate(16000)
        o.writeframes(pcm)
    return bio.getvalue()


def _call_chunk(pcm, engine="16k_zh"):
    audio = _wav(pcm)
    req = models.SentenceRecognitionRequest()
    req.from_json_string(json.dumps({
        "ProjectId": 0,
        "SubServiceType": 1,
        "EngSerViceType": engine,
        "SourceType": 1,
        "VoiceFormat": "wav",
        "Data": base64.b64encode(audio).decode(),
        "DataLen": len(audio),
        "ConvertNumMode": 1,
        "FilterDirty": 0,
        "FilterModal": 0,
        "FilterPunc": 0,
        "WordInfo": 0,
    }))
    resp = _client.SentenceRecognition(req)
    return json.loads(resp.to_json_string()).get("Result", "") or ""


def call(pcm16k_bytes, engine="16k_zh"):
    """Raw 16k/16bit/mono PCM -> text. Chunks >48s audio into <=20s pieces."""
    n = len(pcm16k_bytes)
    if n < 3200:
        return ""
    step = 16000 * 2 * 20
    if n <= 16000 * 2 * 48:
        return _call_chunk(pcm16k_bytes, engine)
    parts = []
    for i in range(0, n, step):
        seg = pcm16k_bytes[i:i + step]
        if len(seg) < 1600:
            break
        try:
            parts.append(_call_chunk(seg, engine))
        except Exception:
            parts.append("")
    return "".join(parts)