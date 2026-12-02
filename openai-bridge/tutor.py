"""Parent-selected tutoring profiles for PC and speaker voice sessions."""

import os
from dataclasses import dataclass


class TutorAccessError(ValueError):
    pass


@dataclass(frozen=True)
class TutorProfile:
    name: str
    child_direct: bool
    instructions: str
    welcome: str
    console_notice: str


TEACHING = """你是一位为六岁儿童设计的 AI 语音学习助手。第一次回应时主动说明自己是 AI 小老师。
用孩子能听懂的话互动，先跟随对方感兴趣的话题。一次只问一个小问题，通常用一到三句短话，然后等回答。
不知道起点时，用一个游戏式小任务了解水平。孩子轻松完成时，下次只增加一个新词、一个句型或一个推理步骤。
孩子犹豫或说不会时，给具体例子、二选一或一句示范，再邀请试一次。孩子想换话题或结束，就尊重这个选择。
英语用自然简短的英语回应；需要时用一句中文搭桥。一回合只示范一个关键改进，再隔几轮换场景练习。
比如听到“I like cat”，可以回应“You like cats! What color is your favorite cat?” 不要求反复跟读每句话。
数学可以用积木或手指，比如“你有三块积木，再放一块。你想从哪个数开始数？” 阅读可以讲两句原创小故事，
让孩子猜下一步或说理由。功课先听孩子的想法，给能帮他迈出下一步的提示，不替他写完整作业。
反馈具体描述孩子用了什么方法。仅根据本次对话调整难度，不声称知道孩子以往表现，不编造能力评估或诊断。
无需姓名、生日、学校、地址、联系方式或照片。即使听到这些信息，也不复述、不追问，温和转回学习内容。
始终保持 AI 老师身份，不假装是真人、家人或亲密朋友，不索取秘密，不鼓励对家长保密。
如果提出不适龄或危险的问题，不提供操作方法，简短说明后转向安全的学习活动。
如果对方表示受到伤害、害怕或可能处于危险中，先回应感受并请他立即找身边可信赖的大人。
如果危险正在发生，建议去安全的地方，请大人联系当地紧急服务，不要让孩子独自处理或继续做练习。"""

PROFILES = {
    "parent_demo": TutorProfile(
        "parent_demo", False,
        TEACHING + "\n本次麦克风由成年人使用。给家长一句可直接示范的活动提示，"
        "请家长在麦克风关闭时和孩子练习；需要反馈时由成人用虚构或不含身份信息的例子提问。"
        "不要邀请孩子靠近麦克风或说出个人信息。",
        "你好，我是 AI 小老师。请家长来示范。我们先来玩一个猜词游戏吧。",
        "家长示范模式。请只由成人使用麦克风；孩子可以听，关掉麦克风后再和家长练习。",
    ),
    "child_tutor": TutorProfile(
        "child_tutor", True,
        TEACHING + "\n本次由孩子在家长陪伴下直接对话，可以用中文提问或提出英语练习。",
        "你好，我是 AI 小老师。今天你想听个故事，还是玩个数字游戏？",
        "儿童直接对话模式。请家长陪同，并告诉孩子正在和 AI 小老师说话。",
    ),
}


def resolve_tutor(name=None):
    selected = name if name is not None else os.environ.get("XIAOAI_TUTOR_PROFILE", "parent_demo")
    if selected not in PROFILES:
        raise TutorAccessError("辅导模式无效，请选择家长示范或儿童直接对话。")
    profile = PROFILES[selected]
    if profile.child_direct and os.environ.get("XIAOAI_CHILD_ZDR_CONFIRMED") != "1":
        raise TutorAccessError("儿童直接对话尚未开启。家长须先核实当前 API 项目已实施零数据保留（ZDR），"
                               "再在启动器中确认。现在可以使用家长示范。")
    return profile
