import json, os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
KINDS = [("web", "Главная страница, % ошибок", "bad"), ("order", "Оформление заказа, % ошибок", "bad"),
         ("read", "Карточка товара, время ответа, с (медиана)", "lat")]
CONF = [("base", "Исходные настройки", "#257de0"), ("tuned", "После настройки", "#f47230")]
STEP = 3
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "text.color": "#191919",
                     "axes.labelcolor": "#666666", "xtick.color": "#666666", "ytick.color": "#666666"})
fig, axes = plt.subplots(3, 1, figsize=(10, 8.2), sharex=True, dpi=150)
for ax, (kind, title, mode) in zip(axes, KINDS):
    for cfg, label, color in CONF:
        buckets = {}
        for n in (1, 2, 3):
            path = f"{HERE}/results/zone-{cfg}-{n}"
            fault = json.load(open(path + ".json"))["fault"]
            for line in open(path + ".tsv"):
                p = line.split("\t")
                t = float(p[0]) - fault
                if p[1] == kind and -12 <= t < 90:
                    ok = p[2] in ("200", "201")
                    if mode == "bad":
                        buckets.setdefault(int(t // STEP), []).append(0 if ok else 100)
                    elif ok:
                        buckets.setdefault(int(t // STEP), []).append(float(p[3]))
        xs = sorted(buckets)
        ys = [sum(buckets[x]) / len(buckets[x]) if mode == "bad" else sorted(buckets[x])[len(buckets[x]) // 2] for x in xs]
        ax.plot([x * STEP + STEP / 2 for x in xs], ys, color=color, lw=2, label=label)
    ax.axvline(0, color="#666666", lw=1, ls=(0, (3, 3)))
    ax.set_title(title, loc="left", fontsize=11)
    ax.grid(axis="y", color="#e6e6e6", lw=0.8)
    ax.set_axisbelow(True)
    ax.set_ylim(0, 105 if mode == "bad" else None)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color("#cccccc")
    ax.tick_params(length=0)
axes[0].text(1, 97, "зона AZ1 отключена", color="#666666", va="top")
axes[0].legend(frameon=False, loc="upper right", ncols=2)
axes[-1].set_xlabel("Секунды от отказа зоны (по 3 прогонам, шаг 3 с)")
axes[-1].set_xlim(-12, 90)
fig.tight_layout()
fig.savefig(f"{HERE}/zone-outage.png")
