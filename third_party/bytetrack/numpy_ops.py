# NumPy adaptation of Ultralytics geometry helpers, AGPL-3.0.
# See LICENSE and PROVENANCE.json in this directory.
import numpy as np


def xywh2ltwh(x):
    y=np.array(x,copy=True);y[...,0]=x[...,0]-x[...,2]/2;y[...,1]=x[...,1]-x[...,3]/2
    return y


def bbox_ioa(a,b,iou=False,eps=1e-7):
    left=np.maximum(a[:,None,:2],b[None,:,:2]);right=np.minimum(a[:,None,2:],b[None,:,2:])
    intersection=np.maximum(right-left,0).prod(2)
    area_b=(b[:,2:]-b[:,:2]).prod(1)
    denominator=area_b[None,:]
    if iou:denominator=denominator+(a[:,2:]-a[:,:2]).prod(1)[:,None]-intersection
    return intersection/(denominator+eps)


def _covariance(boxes):
    a,b=(boxes[:,2:4]**2/12).T;angle=boxes[:,4];c=np.cos(angle);s=np.sin(angle)
    return a*c*c+b*s*s,a*s*s+b*c*c,(a-b)*c*s


def batch_probiou(a,b,eps=1e-7):
    """Probabilistic oriented IoU, same formula as the upstream Torch helper."""
    x1,y1=a[:,0,None],a[:,1,None];x2,y2=b[None,:,0],b[None,:,1]
    a1,b1,c1=[v[:,None] for v in _covariance(a)];a2,b2,c2=[v[None,:] for v in _covariance(b)]
    denominator=(a1+a2)*(b1+b2)-(c1+c2)**2+eps
    t1=((a1+a2)*(y1-y2)**2+(b1+b2)*(x1-x2)**2)/denominator*.25
    t2=((c1+c2)*(x2-x1)*(y1-y2))/denominator*.5
    t3=np.log(((a1+a2)*(b1+b2)-(c1+c2)**2)/(4*np.sqrt(np.maximum(a1*b1-c1*c1,0)*np.maximum(a2*b2-c2*c2,0))+eps)+eps)*.5
    distance=np.clip(t1+t2+t3,eps,100)
    return 1-np.sqrt(1-np.exp(-distance)+eps)
