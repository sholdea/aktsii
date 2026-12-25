"""Tiny character-level GPT in pure NumPy with a small reverse-mode autograd.

Built following the arc of Andrej Karpathy's "Neural Networks: Zero to Hero":
micrograd (autograd) -> makemore (character language modelling) -> Let's build GPT
(self-attention, transformer blocks). No PyTorch needed.

This is a teaching model. It is NOT a copy of any assistant, has no memory of
any user, and only knows the small open text in data.txt.
"""
import numpy as np

rng = np.random.default_rng(42)

def _unbroadcast(g, shape):
    while g.ndim > len(shape):
        g = g.sum(axis=0)
    for i, s in enumerate(shape):
        if s == 1 and g.shape[i] != 1:
            g = g.sum(axis=i, keepdims=True)
    return g.reshape(shape)

class Tensor:
    def __init__(self, data, parents=(), backward=None):
        self.data = np.asarray(data, dtype=np.float64)
        self.grad = np.zeros_like(self.data)
        self.parents = parents
        self._backward = backward or (lambda: None)

    @property
    def shape(self): return self.data.shape

    def backward(self):
        topo, seen = [], set()
        def build(t):
            if id(t) in seen: return
            seen.add(id(t))
            for p in t.parents: build(p)
            topo.append(t)
        build(self)
        self.grad = np.ones_like(self.data)
        for t in reversed(topo):
            t._backward()

    def __add__(self, other):
        other = other if isinstance(other, Tensor) else Tensor(other)
        out = Tensor(self.data + other.data, (self, other))
        def bw():
            self.grad += _unbroadcast(out.grad, self.shape)
            other.grad += _unbroadcast(out.grad, other.shape)
        out._backward = bw
        return out
    __radd__ = __add__

    def __mul__(self, other):
        other = other if isinstance(other, Tensor) else Tensor(other)
        out = Tensor(self.data * other.data, (self, other))
        def bw():
            self.grad += _unbroadcast(out.grad * other.data, self.shape)
            other.grad += _unbroadcast(out.grad * self.data, other.shape)
        out._backward = bw
        return out
    __rmul__ = __mul__

    def __neg__(self): return self * -1.0
    def __sub__(self, other): return self + (-other if isinstance(other, Tensor) else -other)
    def __rsub__(self, other): return Tensor(other) + (-self)

    def __truediv__(self, other):
        other = other if isinstance(other, Tensor) else Tensor(other)
        return self * other.pow(-1.0)

    def pow(self, p):
        out = Tensor(self.data ** p, (self,))
        def bw():
            self.grad += out.grad * p * self.data ** (p - 1)
        out._backward = bw
        return out

    def exp(self):
        out = Tensor(np.exp(self.data), (self,))
        out._backward = lambda: setattr(self, 'grad', self.grad + out.grad * out.data)
        return out

    def log(self):
        out = Tensor(np.log(self.data), (self,))
        out._backward = lambda: setattr(self, 'grad', self.grad + out.grad / self.data)
        return out

    def relu(self):
        out = Tensor(np.maximum(0, self.data), (self,))
        out._backward = lambda: setattr(self, 'grad', self.grad + out.grad * (self.data > 0))
        return out

    def matmul(self, other):
        out = Tensor(self.data @ other.data, (self, other))
        def bw():
            ga = out.grad @ np.swapaxes(other.data, -1, -2)
            gb = np.swapaxes(self.data, -1, -2) @ out.grad
            self.grad += _unbroadcast(ga, self.shape)
            other.grad += _unbroadcast(gb, other.shape)
        out._backward = bw
        return out
    __matmul__ = matmul

    def transpose(self, axes):
        out = Tensor(np.transpose(self.data, axes), (self,))
        inv = np.argsort(axes)
        out._backward = lambda: setattr(self, 'grad', self.grad + np.transpose(out.grad, inv))
        return out

    def reshape(self, shape):
        out = Tensor(self.data.reshape(shape), (self,))
        out._backward = lambda: setattr(self, 'grad', self.grad + out.grad.reshape(self.shape))
        return out

    def sum(self, axis=None, keepdims=False):
        out = Tensor(self.data.sum(axis=axis, keepdims=keepdims), (self,))
        def bw():
            g = out.grad
            if axis is not None and not keepdims:
                g = np.expand_dims(g, axis)
            self.grad += np.broadcast_to(g, self.shape)
        out._backward = bw
        return out

    def mean(self, axis=None, keepdims=False):
        n = self.data.size if axis is None else self.shape[axis]
        return self.sum(axis=axis, keepdims=keepdims) * (1.0 / n)

    def softmax(self, axis=-1):
        x = self.data - self.data.max(axis=axis, keepdims=True)
        e = np.exp(x)
        s = e / e.sum(axis=axis, keepdims=True)
        out = Tensor(s, (self,))
        def bw():
            dot = (out.grad * s).sum(axis=axis, keepdims=True)
            self.grad += s * (out.grad - dot)
        out._backward = bw
        return out

def embedding(table, idx):
    """table: Tensor (V, D); idx: int array (...) -> Tensor (..., D)"""
    out = Tensor(table.data[idx], (table,))
    def bw():
        np.add.at(table.grad, idx, out.grad)
    out._backward = bw
    return out

def layernorm(x, g, b, eps=1e-5):
    mu = x.mean(axis=-1, keepdims=True)
    xc = x - mu
    var = (xc * xc).mean(axis=-1, keepdims=True)
    xn = xc * (var + eps).pow(-0.5)
    return xn * g + b

class Linear:
    def __init__(self, din, dout, scale=None):
        s = scale or (1.0 / np.sqrt(din))
        self.w = Tensor(rng.normal(0, s, (din, dout)))
        self.b = Tensor(np.zeros(dout))
    def __call__(self, x): return x @ self.w + self.b
    def params(self): return [self.w, self.b]

class Block:
    def __init__(self, d, heads, ctx):
        self.d, self.heads, self.ctx = d, heads, ctx
        self.ln1g, self.ln1b = Tensor(np.ones(d)), Tensor(np.zeros(d))
        self.ln2g, self.ln2b = Tensor(np.ones(d)), Tensor(np.zeros(d))
        self.qkv = Linear(d, 3 * d)
        self.proj = Linear(d, d, scale=0.02)
        self.fc1 = Linear(d, 4 * d)
        self.fc2 = Linear(4 * d, d, scale=0.02)
        mask = np.triu(np.ones((ctx, ctx)), k=1) * -1e9
        self.mask = Tensor(mask)
    def __call__(self, x):
        B, T, D = x.shape
        h = layernorm(x, self.ln1g, self.ln1b)
        qkv = self.qkv(h)  # B,T,3D
        # split q,k,v by slicing columns via matmul with selector matrices
        def part(i):
            sel = np.zeros((3 * D, D)); sel[i * D:(i + 1) * D] = np.eye(D)
            return qkv @ Tensor(sel)
        q, k, v = part(0), part(1), part(2)
        hd = D // self.heads
        def heads(t): return t.reshape((B, T, self.heads, hd)).transpose((0, 2, 1, 3))
        q, k, v = heads(q), heads(k), heads(v)
        att = (q @ k.transpose((0, 1, 3, 2))) * (1.0 / np.sqrt(hd)) + self.mask
        att = att.softmax(axis=-1)
        y = att @ v  # B,H,T,hd
        y = y.transpose((0, 2, 1, 3)).reshape((B, T, D))
        x = x + self.proj(y)
        h = layernorm(x, self.ln2g, self.ln2b)
        x = x + self.fc2(self.fc1(h).relu())
        return x
    def params(self):
        return [self.ln1g, self.ln1b, self.ln2g, self.ln2b] + \
               self.qkv.params() + self.proj.params() + self.fc1.params() + self.fc2.params()

class TinyGPT:
    def __init__(self, vocab, d=32, heads=4, layers=2, ctx=32):
        self.vocab, self.d, self.ctx = vocab, d, ctx
        self.tok = Tensor(rng.normal(0, 0.02, (vocab, d)))
        self.pos = Tensor(rng.normal(0, 0.02, (ctx, d)))
        self.blocks = [Block(d, heads, ctx) for _ in range(layers)]
        self.lnf_g, self.lnf_b = Tensor(np.ones(d)), Tensor(np.zeros(d))
        self.head = Linear(d, vocab, scale=0.02)
    def __call__(self, idx):
        B, T = idx.shape
        x = embedding(self.tok, idx) + embedding(self.pos, np.arange(T))
        for blk in self.blocks:
            x = blk(x)
        x = layernorm(x, self.lnf_g, self.lnf_b)
        return self.head(x)  # B,T,V logits
    def params(self):
        ps = [self.tok, self.pos, self.lnf_g, self.lnf_b] + self.head.params()
        for blk in self.blocks: ps += blk.params()
        return ps
    def num_params(self):
        return sum(p.data.size for p in self.params())

def cross_entropy(logits, targets):
    """logits Tensor (B,T,V), targets int (B,T)"""
    B, T, V = logits.shape
    p = logits.reshape((B * T, V)).softmax(axis=-1)
    onehot = np.zeros((B * T, V)); onehot[np.arange(B * T), targets.reshape(-1)] = 1.0
    picked = (p * Tensor(onehot)).sum(axis=-1)
    return -(picked + 1e-12).log().mean()
