// 切口 9 / SMP-DICT-OOB-09 的 canonical 越界帧（甲路径口径）。
// 必须与 backend/bytefence/codec/dict_oob_ref.py 的 build_smp_dict_oob_09() 逐字节一致：
// 字典表 2 项（编号 1、2，表长 2），0x0005 引用编号 9（表外），尾随空洞载荷。
export const DICT_OOB_09_HEX =
  "42463032010004000000100001646963742d656e7472792d6f6e65" +
  "0004000000100002646963742d656e7472792d74776f0005000000020009" +
  "0001000000937b227265636f72645f6964223a225245432d444943542d4f4f422d30392d484f4c4c4f57222c227469746c65223a22534d502d444943542d4f4f422d303920e7a9bae6b49ee5ad97e6aeb5222c22626f6479223a22e8a1a8e5a496e5bc95e794a8e8a7a3e69e90e5819ce4bd8fefbc8ce69cace69da1e4b88de5be97e8bf9be585a5e6ada3e5bc8fe8aeb0e5bd95e5868c227d";

export function buildCutBody(cut, sessionCode, streamId) {
  const base = { session_code: sessionCode, stream_id: streamId || "demo-stream" };
  if (cut === 9) {
    // 切口 9 直接投喂 SMP-DICT-OOB-09 越界样本，触发真实甲路径拦截裁决。
    return { session_code: sessionCode, hex_body: DICT_OOB_09_HEX };
  }
  if (cut === 10 || cut === 15) {
    if (cut === 15) {
      return {};
    }
    return { session_code: sessionCode };
  }
  if (cut === 12 || cut === 13) {
    return base;
  }
  if (cut === 14) {
    return { session_code: sessionCode, last_block: 3 };
  }
  if (cut === 2) {
    return { session_code: sessionCode, hex_body: "42414430" };
  }
  return { session_code: sessionCode, hex_body: "424630320100" };
}
