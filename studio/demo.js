// Fictional, memory-only examples. No network, storage, AI calls or review writes.
function demoProjects() {
  const taskNames = ["早餐怎么吃，更有利于控糖？", "久坐之后，如何科学活动？", "睡眠与生物钟"];
  return taskNames.map((name, index) => {
    const duration = [92, 76, 103][index],
      k = duration / 92;
    const t = (kind, label, rows) => ({
      kind,
      label,
      ranges: rows.map(([start, end, label], i) => ({
        id: kind + i,
        label,
        start_s: start * k,
        end_s: end * k,
        duration_s: (end - start) * k,
      })),
    });
    const tracks = [
      t("video", "主口播", [
        [0, 17, "01 · 开场"],
        [17, 39, "02 · 常见误区"],
        [39, 68, "03 · 核心建议"],
        [68, 92, "04 · 总结"],
      ]),
      t("shots", "AI 空镜", [
        [5, 14, "空镜 01"],
        [26, 37, "空镜 02"],
        [52, 64, "空镜 03"],
        [76, 86, "空镜 04"],
      ]),
      t("kinetic", "文字动效", [
        [0, 4.5, "标题"],
        [15, 23, "误区"],
        [40, 49, "重点词"],
        [65, 72, "建议"],
        [87, 92, "结尾"],
      ]),
      t("namebar", "人名条", [[0, 8, "医师"]]),
      t(
        "subtitles",
        "字幕",
        Array.from({ length: 19 }, (_, i) => [i * 4.85, Math.min(92, i * 4.85 + 4.48), "字幕 " + (i + 1)]),
      ),
      t("voice", "人声", [[0, 92, "口播音频"]]),
      t("sfx", "音效", [
        [0.5, 3.5, "入场"],
        [15.2, 18, "强调"],
        [40.2, 43, "强调"],
        [65, 68, "转场"],
        [87, 90, "结束"],
      ]),
    ];
    const order = [
      "audit",
      "roughcut",
      "verify",
      "shots",
      "namebar",
      "kinetic",
      "sfx",
      "compose",
      "register",
    ];
    const makeSteps = (v) =>
      Object.fromEntries(
        order.map((m, i) => [
          m,
          {
            status: "done",
            attempt: m + v,
            reused: i < 5 && v > 1,
            elapsed_ms: [102, 320, 246, 85, 76, 8720, 487, 3640, 110][i],
            outputs: {
              file:
                "演示项目 / EP0" +
                (index + 1) +
                " / V0" +
                v +
                " / " +
                (m === "compose" ? "draft_content.json" : m + ".json"),
            },
          },
        ]),
      );
    const ids = [3, 2, 1],
      now = Date.now() / 1000;
    const jobs = ids.map((v, i) => ({
      id: "example-" + v,
      created: now - 300 - i * 3650,
      finished: now - 286 - i * 3650,
      action: ["rerun", "resume", "run"][i],
      module: !i ? "kinetic" : null,
      node: "Studio 01",
      status: "generated",
      progress: { id: v, steps: makeSteps(v) },
    }));
    const versions = ids.map((v, i) => ({
      id: v,
      created: new Date(jobs[i].created * 1000).toISOString(),
      label: ["调整文字动效", "更新空镜素材", "初版"][i],
      preset: "clinical-blue",
      modules: Object.fromEntries(order.map((m, j) => [m, m + (v === 3 && j < 5 ? 2 : v)])),
    }));
    const assets = tracks
      .filter((t) => !["video", "subtitles", "voice"].includes(t.kind))
      .flatMap((t) =>
        t.ranges.map((r, i) => ({
          id: r.id,
          category: t.kind,
          path:
            "示例 / " +
            t.label +
            "_" +
            String(i + 1).padStart(2, "0") +
            ({ sfx: ".wav", namebar: ".png" }[t.kind] || ".mov"),
          tags: [r.label, t.label],
          size_bytes: Math.floor((r.end_s - r.start_s) * 309741),
          review_status: "pending",
          reused: i % 2 === 0,
        })),
      );
    return {
      id: "example" + index,
      name,
      project: "广济医疗科普",
      node: "Studio 01",
      online: true,
      status: "generated",
      jobs,
      recipe: {
        order,
        preset: "clinical-blue@1.0.0",
        theme: "clinical-blue",
        capabilities: {
          platform: "演示",
          python: "3.12",
          node: true,
          ffmpeg: true,
          ffprobe: true,
          disk_free_bytes: 236 * 2 ** 30,
        },
      },
      details: {
        history: { current: 3, versions, locked: false, last_success: 3, accepted: null },
        current_steps: jobs[0].progress.steps,
        library: {
          assets,
          asset_count: assets.length,
          reused_count: assets.filter((a) => a.reused).length,
          costs_by_currency: {},
        },
        timeline: { duration_s: duration, tracks, issues: [], canvas: { width: 1080, height: 1920 } },
      },
    };
  });
}
