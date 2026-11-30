# 待办与已完成

待办(下一步):
1. 完善目录骨架 + config + tools 实现(按 AGENT/ 各 Agent「步骤详细口径」)
2. 编写金样本 fixtures 与 L1 测试
3. 定义 train/test/oot 与 base_data/test_data 的派生映射(划分细节暂不讨论)
4. 定义最终报告(final_report)产物 schema 与细节(当前仅注册占位)
5. 定义步骤重跑语义与上游产物写回规则(幂等重置、写入者/时间标记)

已完成:
1. 用户创建 GitHub 仓库后完成初始化 push
2. 搭建目录骨架 + config + tools 实现
3. 决策点交互位置统一事实源:webui 对话列嵌入通用确认卡(schema 驱动渲染器,全决策点复用);回传「[CONFIRM] JSON」走 /api/chat;契约见 AGENT/main_agent.md「决策点结构化确认契约」