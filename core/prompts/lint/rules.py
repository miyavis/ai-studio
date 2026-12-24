"""Rule catalogue, limits and shared patterns."""
from __future__ import annotations

import re


ERROR = "error"
WARN = "warn"

# --- 官方数值边界 -----------------------------------------------------------
H3_MIN_SEC = 4.0                     # MiniMax H3：output duration 4-15 s
H3_MAX_SEC = 15.0
H3_FPS = 24                          # H3 输出 24 FPS
ACE_CAPTION_MAX_CHARS = 512          # ACE-Step INFERENCE.md: caption max 512 characters
T2I_MIN_WORDS = 200                  # Qwen-Image-2.1 t2i 模板：约 20 句 / 400-500 词
H3_I2V_MIN_WORDS = 150               # base-en.txt 逐镜详述要求（拼接后正文）
H3_REF2VA_MIN_WORDS = 350            # ref-en.txt：detailed_description 通常 350-500 词
H3_REF2VA_MAX_WORDS = 500

SPEECH_SECONDS_PER_CHAR = 0.33       # 实测中文中性语速（秒/字）
SLOW_SPEECH_SECONDS_PER_CHAR = 0.50  # 实测中文「语速很慢」instruct（秒/字）
SPEECH_SECONDS_PER_EN_WORD = 0.42    # 实测英文单词中性语速（秒/词）
SLOW_SPEECH_SECONDS_PER_EN_WORD = 0.62
LINE_TAIL_TOLERANCE_SEC = 0.5

REF2VA_MAX_IMAGES = 9
REF2VA_MAX_VIDEOS = 3
REF2VA_MAX_AUDIOS = 3
REF2VA_MAX_FILES = 12

# Qwen3-TTS README 的 speaker 母语表（官方原文，不得凭记忆改写）
SPEAKER_NATIVE_LANGUAGE = {
    "Vivian": "Chinese",
    "Serena": "Chinese",
    "Uncle_Fu": "Chinese",
    "Dylan": "Chinese (Beijing Dialect)",
    "Eric": "Chinese (Sichuan Dialect)",
    "Ryan": "English",
    "Aiden": "English",
    "Ono_Anna": "Japanese",
    "Sohee": "Korean",
}

SPEAKER_ALIAS_KEYWORDS = (
    ("萝莉", ("萝莉", "小女孩", "少女", "萌妹", "妹妹")),
    ("女主", ("女", "姐", "娘", "公主", "皇后", "太太")),
    ("反派", ("反派", "魔", "恶", "BOSS", "boss")),
    ("老者", ("老", "爷", "师父", "长老", "系统")),
    ("男主", ("男主", "少爷", "殿下", "将军", "战神")),
)

# --- 预编译正则模式 ---------------------------------------------------------
RANGE_BRACKET_RE = re.compile(r"\[\s*\d+(?:\.\d+)?\s*s\s*[-–~]\s*\d+(?:\.\d+)?\s*s\s*\]", re.I)
RANGE_WORD_RE = re.compile(
    r"\bfrom\s+(?:\d{2}:\d{2}(?:\.\d+)?|\d+(?:\.\d+)?\s*s(?:econds)?)\s+to\s+"
    r"(?:\d{2}:\d{2}(?:\.\d+)?|\d+(?:\.\d+)?\s*s(?:econds)?)",
    re.I,
)
NEGATIVE_RE = re.compile(
    r"\b(?:no|without|avoid|free\s+of|must\s+not|never|don't|do\s+not)\s+(?:any\s+)?"
    r"(?:text|letters|words|watermark|subtitle|caption|logo|dialogue|narration|speech|voice|voices|"
    r"singing|vocals|music|band|people|crowd|camera\s?move\w*|zoom|pan|tilt|cut|fade|"
    r"deformed|extra\s+limbs|bad\s+hands|blurry|artifacts|distortion|noise|"
    r"sheer\s+fabric|see[-\s]?through(?:\s+\w+)?|bare\s+skin|exposed\s+skin|holes)\b",
    re.I,
)
RATIO_RE = re.compile(
    r"\b\d{1,2}\s*:\s*\d{1,2}\b|\b\d{3,4}\s*[x×]\s*\d{3,4}\b|"
    r"\b(?:4|8|16|32)\s?k\b|\b1080p?\b|\b720p\b",
    re.I,
)
_TIMESTAMP_RE = re.compile(r"(?:\bAt\s+)?\b\d{1,2}:\d{2}(?::\d{2})?\.\d+\b")
CAMERA_MOVE_RE = re.compile(
    r"\bcamera\s+(?:slowly\s+|quickly\s+)?"
    r"(?:pans?|tilts?|trucks?|pedestals?|pushes?|pulls?|dollies?|tracks?|cranes?|zooms?|orbits?)\b",
    re.I,
)
BOOSTER_RE = re.compile(
    r"\b(?:unreal\s+engine(?:\s*\d+)?|octane\s+render|vray|corona\s+render|trending\s+on\s+artstation"
    r"|masterpiece|best\s+quality|ultra[-\s]?detailed|highly[-\s]?detailed|high\s+resolution"
    r"|photorealistic\s+3d\s+render|studio\s+lighting\s+setup)\b",
    re.I,
)
H3_ABSTRACT_ADJECTIVE_RE = re.compile(
    r"\b(?:cinematic|photorealistic|hyperrealistic|stunning|beautiful|gorgeous|breathtaking|masterpiece)\b",
    re.I,
)
NUMERIC_AGE_RE = re.compile(r"\b(?:\d{1,3}[-\s]?(?:year|yr|yo)s?[-\s]?old|aged\s+\d{1,3})\b", re.I)
ELLIPSIS_RE = re.compile(r"…|\.\.\.")
SLOW_RATE_RE = re.compile(r"很慢|极慢|格外慢|缓慢|语速慢|slow(?:ly)?\b|very\s+slow", re.I)
INSTRUMENTAL_BAN_TAG_RE = re.compile(
    r"\b(?:no\s+vocals?|without\s+vocals?|non[-\s]?vocal|instrumental)\b", re.I
)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
EN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
SPLIT_TERMS_RE = re.compile(r"[,;\n，；]")

RULES: dict[str, tuple[str, str]] = {
    "h3_range_notation": (ERROR, "MiniMax H3：用单一时间点 At 00:05.000，禁止 [5s-8s] 区间写法"),
    "h3_shot_label_written_in": (WARN, "MiniMax H3：At 时间戳只标真切镜点，[Shot 1] 由脚本自动补齐"),
    "h3_negative_directive": (ERROR, "MiniMax H3：cfg 1 无负面分支，禁列清单反而引入概念"),
    "h3_canvas_ratio_written_in": (ERROR, "MiniMax H3：画幅交给 width/height，提示词不写比例"),
    "h3_abstract_adjectives": (WARN, "MiniMax H3：少用 cinematic / beautiful 等抽象画质词，改写具体物理动作"),
    "h3_canvas_not_multiple_of_32": (ERROR, "MiniMax H3：输出尺寸必须是 32 的倍数"),
    "h3_canvas_changed": (ERROR, "MiniMax H3：改画布会改视频 latent，同 seed 台词与服从度都变，重渲不可比"),
    "h3_duration_out_of_range": (ERROR, "MiniMax H3：官方输出时长 4-15 秒"),
    "fl2va_first_frame_prompt_missing": (ERROR, "FL2VA：每镜需要首帧画面描述"),
    "fl2va_endpoint_prompt_missing": (ERROR, "FL2VA：每镜需要尾帧提示词或可推导的动作终点"),
    "fl2va_transition_missing": (ERROR, "FL2VA：提示词必须描述首帧到尾帧的过渡"),
    "h3_ref_limit_exceeded": (ERROR, "MiniMax H3 Ref2VA：≤9 图 / ≤3 视频 / ≤3 音频 / 总文件 ≤12"),
    "h3_scheduler_off_official": (WARN, "pi-H3 1.5：2 步与 4 步都用 max_raw_t 1.0、final_step_size_scale 0.5"),
    "h3_lip_sync_cast_conflict": (ERROR, "画内口型必须由当前镜头 cast 中可见的角色驱动"),
    "h3_frame_snap": (WARN, "H3 帧数吸附 17k+5 后与请求镜长差 >1 帧，音画对轴会漂"),
    "h3_thin_prompt": (WARN, "MiniMax H3：按模式补足具体视觉/动作细节；Ref2VA 的 detailed_description 通常为 350-500 英文词"),
    "h3_overlong_prompt": (WARN, "MiniMax H3 Ref2VA 的 detailed_description 通常为 350-500 英文词；删掉重复模板和无关动作"),
    "h3_motion_overloaded": (WARN, "MiniMax H3：一镜用一个主动作和有动机的运镜，避免多段动作与多次换向抢节奏"),
    "h3_ref2va_structure": (ERROR, "MiniMax H3 Ref2VA：必须按官方六段字段名与顺序组织完整提示词"),
    "t2i_ratio_or_resolution": (ERROR, "Qwen-Image 2.1：描述中不写宽高比与分辨率（含 style_suffix 拼接后）"),
    "t2i_quality_booster": (ERROR, "Qwen-Image 2.1：不写画质堆叠词与渲染器名（含 style_suffix 拼接后）"),
    "t2i_numeric_age": (ERROR, "Qwen-Image 2.1：年龄写人生阶段，不写数字"),
    "t2i_style_negative_conflict": (ERROR, "style_suffix 与 negative_prompt 互相否定，实机 A/B 已验证只改一边无效"),
    "t2i_thin_prompt": (WARN, "Qwen-Image 2.1 模板约 20 句 / 400-500 词，过薄会丢构图服从"),
    "t2i_steps_low": (WARN, "Qwen-Image 2.1：发布管线 40-50 步，手指类细节约 30 步才收敛"),
    "t2i_negative_ignored": (WARN, "ComfyUI Qwen-Image：cfg 1 时跳过 negative 分支，负面词完全不生效"),
    "tts_speaker_language_mismatch": (ERROR, "Qwen3-TTS：建议用每个 speaker 的母语取最佳效果"),
    "tts_rate_conflicts_with_duration": (ERROR, "Qwen3-TTS：instruct 写慢语速时实测秒/字约 0.5，短镜装不下"),
    "tts_line_overruns_shot": (ERROR, "台词按语速估算已超出镜长，成片必然剪切或留空档"),
    "tts_ellipsis_in_line": (WARN, "MiniMax H3：省略号常伤清晰度"),
    "ace_caption_too_long": (ERROR, "ACE-Step 1.5：caption 上限 512 字符"),
    "ace_instrumental_negative_tags": (WARN, "ACE-Step：器乐开关是 lyrics=[Instrumental]，官方要求 tags 避免互斥描述"),
    "ace_language_set_for_instrumental": (WARN, "ACE-Step 1.5：纯器乐轨 language 应留 unknown"),
    "ace_seed_randomized": (WARN, "ACE-Step 官方 For Consistency：固定 seed、use_random_seed=False"),
    "workflow_format_unsupported": (WARN, "工作流 JSON 非 ComfyUI API 格式（缺少 inputs），节点级规则未生效"),
}
