"""Select the existing Torch runtime or an equivalent exported ONNX runtime."""
import gc
import importlib.metadata
import os


def lightweight():return os.environ.get('IIM_INFERENCE_BACKEND')=='onnx'


def yolo_class():
    if lightweight():
        from src.onnx_yolo import OnnxYOLO
        return OnnxYOLO
    from ultralytics import YOLO
    return YOLO


def configure_threads():
    if lightweight():
        import cv2
        cv2.setNumThreads(1)
    else:
        import torch
        torch.set_num_threads(4)


def runtime_info():
    package='onnxruntime' if lightweight() else 'torch'
    return dict(engine=package,version=importlib.metadata.version(package))


def release_runtime():
    """Free native inference arenas before another job or a document export."""
    if lightweight():
        from src.onnx_yolo import session
        from src.number_plates import engine
        session.cache_clear();engine.cache_clear();gc.collect()
        import sys
        if sys.platform.startswith('linux'):
            import ctypes
            trim=getattr(ctypes.CDLL(None),'malloc_trim',None)
            if trim is not None:
                trim.argtypes=[ctypes.c_size_t];trim.restype=ctypes.c_int;trim(0)


def ffmpeg_threads():return ['-threads','1','-filter_threads','1'] if lightweight() else []


def video_capture(path):
    import cv2
    if lightweight():return cv2.VideoCapture(str(path),cv2.CAP_FFMPEG,[cv2.CAP_PROP_N_THREADS,1])
    return cv2.VideoCapture(str(path))
