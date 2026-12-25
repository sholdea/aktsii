"""Train TinyGPT on data.txt (original open phrases, no personal data) and generate text."""
import numpy as np
from model import TinyGPT, cross_entropy

text = open('data.txt', encoding='utf-8').read()
chars = sorted(set(text))
stoi = {c: i for i, c in enumerate(chars)}
itos = {i: c for c, i in stoi.items()}
data = np.array([stoi[c] for c in text], dtype=np.int64)
CTX, BATCH, STEPS = 32, 16, 400
model = TinyGPT(vocab=len(chars), d=32, heads=4, layers=2, ctx=CTX)
print(f"vocab={len(chars)} chars={len(text)} params={model.num_params()}")
params = model.params()
m = [np.zeros_like(p.data) for p in params]
v = [np.zeros_like(p.data) for p in params]
rng = np.random.default_rng(7)
for step in range(1, STEPS + 1):
    ix = rng.integers(0, len(data) - CTX - 1, BATCH)
    x = np.stack([data[i:i + CTX] for i in ix])
    y = np.stack([data[i + 1:i + CTX + 1] for i in ix])
    loss = cross_entropy(model(x), y)
    for p in params: p.grad = np.zeros_like(p.data)
    loss.backward()
    lr = 3e-3 if step < 300 else 1e-3
    for i, p in enumerate(params):
        g = np.clip(p.grad, -1, 1)
        m[i] = 0.9 * m[i] + 0.1 * g
        v[i] = 0.999 * v[i] + 0.001 * g * g
        mh = m[i] / (1 - 0.9 ** step); vh = v[i] / (1 - 0.999 ** step)
        p.data -= lr * mh / (np.sqrt(vh) + 1e-8)
    if step % 50 == 0 or step == 1:
        print(f"step {step:4d} loss {float(loss.data):.3f}")
np.savez('weights.npz', **{f"p{i}": p.data for i, p in enumerate(params)},
         chars=np.array(chars))
# generate
def generate(prompt="guten morgen. ", n=160, temp=0.8):
    ids = [stoi.get(c, 0) for c in prompt.lower()]
    for _ in range(n):
        ctx = np.array([ids[-CTX:]], dtype=np.int64)
        if ctx.shape[1] < CTX:
            ctx = np.pad(ctx, ((0, 0), (CTX - ctx.shape[1], 0)))
        logits = model(ctx).data[0, -1] / temp
        p = np.exp(logits - logits.max()); p /= p.sum()
        ids.append(int(rng.choice(len(chars), p=p)))
    return ''.join(itos[i] for i in ids)
print("\n--- sample ---")
print(generate())
