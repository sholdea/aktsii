import numpy as np
from model import Tensor
rng=np.random.default_rng(0)
a=Tensor(rng.normal(size=(3,4))); b=Tensor(rng.normal(size=(4,2)))
def f(): return ((a@b).relu()*2).sum() + (a*a).mean()
loss=f(); loss.backward()
eps=1e-6; num=np.zeros_like(a.data)
for i in range(3):
 for j in range(4):
  old=a.data[i,j]; a.data[i,j]=old+eps; lp=float(f().data)
  a.data[i,j]=old-eps; lm=float(f().data); a.data[i,j]=old
  num[i,j]=(lp-lm)/(2*eps)
print("max grad error", np.abs(num-a.grad).max())
assert np.abs(num-a.grad).max()<1e-5
print("verify OK")
