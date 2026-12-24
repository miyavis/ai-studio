"""Authored shot-review prompts, distinct from technical media measurements."""
from __future__ import annotations

_PROFILES = {
    "dialogue": (
        ("eyeline", "核对人物视线、轴线及正反打是否接得上。", "depth"),
        ("face_expression", "核对说话人、表情和脸部清晰度。", "face"),
    ),
    "action": (
        ("action_silhouette", "核对关键动作、肢体剪影和接触点；视频看起势、发力与收势。", "pose"),
        ("hands_and_contact", "核对手指数量、抓握姿态和接触物体。", "hand"),
    ),
    "establishing": (
        ("geography", "核对地标、进出方向和前中后景能否清楚交代场景。", "depth"),
    ),
    "object": (
        ("prop_readability", "核对道具形状、朝向、关键细节和状态是否正确、可读。", "prop"),
        ("object_outline", "轮廓或透视偏差较大时核对预演边缘图。", "canny"),
    ),
}


def manual_review(route, shot, media_kinds):
    """Build a human checklist from authored intent, not a semantic verdict."""
    route = route or {}
    settings = shot.get("production")
    settings = settings if isinstance(settings, dict) else {}
    director = route.get("director_camera")
    camera = director.get("camera") if isinstance(director, dict) else settings.get("camera")
    camera = camera if isinstance(camera, dict) else {}
    category = route.get("category")
    if not isinstance(category, str):
        category = "standard"
    profile = "object" if camera.get("shot_size") == "insert" else category
    rows = list(_PROFILES.get(profile, ()))
    if shot.get("cast") or profile in {"dialogue", "action"}:
        rows += [("identity", "与已批准的角色参考对照，核对脸形、发型和辨识特征。", "identity"),
                 ("wardrobe", "对照上一镜，核对服装与配饰是否按剧情变化。", "wardrobe")]
    if camera:
        rows.append(("camera_intent", "核对景别、机位、视角、构图和主体位置是否符合已写明的意图。", "depth"))
    if "video" in media_kinds:
        rows += [("motion", "检查运动方向、首尾姿势和镜头动作，重点看切点前后。", "motion"),
                 ("timing", "对照编辑时间线核对动作、节拍或台词标记；时长通过不代表时点正确。", "timing")]
        if profile == "dialogue" or shot.get("lip_sync") is True:
            rows.append(("lip_sync", "人工核对发音与口型；未进行同步识别。", None))
    if not rows:
        rows.append(("composition", "核对主体清晰度、构图及画面是否传达预期叙事。", "depth"))
    return {"basis": "authored-intent-human-review-only", "profile": profile,
            "checks": [{"id": ident, "status": "needs_review", "question": question, "defect": defect}
                       for ident, question, defect in rows]}
