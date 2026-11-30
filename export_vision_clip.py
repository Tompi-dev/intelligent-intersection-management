"""Export an annotated clip from recorded model results, without rerunning YOLO."""
import argparse
import json
from pathlib import Path
import subprocess
import cv2
from src.vision import write_json, project


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',type=Path,required=True)
    p.add_argument('--start',type=float,default=35)
    p.add_argument('--seconds',type=float,default=15)
    a=p.parse_args();data=json.loads((a.run/'result.json').read_text())
    frames=[f for f in data['frames'] if a.start<=f['time_s']<a.start+a.seconds]
    if not frames:p.error('No recorded frames in that interval')
    out=a.run/'annotated-demo.mp4'
    if out.exists():p.error('annotated-demo.mp4 already exists; preserve existing exports')
    temporary=a.run/'annotated-demo.avi'
    cap=cv2.VideoCapture(str(a.run/'video.mp4'))
    writer=cv2.VideoWriter(str(temporary),cv2.VideoWriter_fourcc(*'MJPG'),data['processed_fps'],(960,540))
    if not writer.isOpened():raise RuntimeError('Cannot open video writer')
    try:
        for f in frames:
            cap.set(cv2.CAP_PROP_POS_MSEC,f['time_s']*1000)
            ok,image=cap.read()
            if not ok:raise RuntimeError('Unable to read corresponding video frame')
            image=cv2.resize(image,(960,540))
            for gate in data['profile']['gates']:
                matrix=f.get('scene_transform')
                if matrix is None:continue
                a0,b0=project(gate['a'],matrix),project(gate['b'],matrix)
                cv2.line(image,tuple(int(x*s) for x,s in zip(a0,(960,540))),
                    tuple(int(x*s) for x,s in zip(b0,(960,540))),(180,220,110),2)
            for d in f['detections']:
                x,y,r,b=[int(n*(960 if i%2==0 else 540)) for i,n in enumerate(d['box'])]
                colour=(110,180,240) if d['stopped'] else (235,170,195)
                cv2.rectangle(image,(x,y),(r,b),colour,2)
                label=f"#{d['id']}" if r-x<45 else f"{d['class']} #{d['id']} {d['confidence']:.0%}"
                cv2.putText(image,label,(x,max(16,y-6)),cv2.FONT_HERSHEY_SIMPLEX,.4,colour,1,cv2.LINE_AA)
            layer=image.copy();cv2.rectangle(layer,(0,0),(960,52),(40,30,48),-1)
            cv2.rectangle(layer,(0,497),(960,540),(40,30,48),-1)
            image=cv2.addWeighted(layer,.88,image,.12,0)
            cv2.putText(image,'INTERSECTION LAB   /   '+data['manifest']['model']+' + ByteTrack',(22,33),cv2.FONT_HERSHEY_SIMPLEX,.65,(237,224,250),1,cv2.LINE_AA)
            label=f"VIDEO t={f['time_s']:.1f}s   |   {f['cumulative']} line passages   |   {len(f['detections'])} detections"
            cv2.putText(image,label,(22,521),cv2.FONT_HERSHEY_SIMPLEX,.48,(237,224,250),1,cv2.LINE_AA)
            writer.write(image)
    finally:cap.release();writer.release()
    subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-i',str(temporary),'-an','-c:v','libx264',
        '-crf','23','-movflags','+faststart',str(out)],check=True)
    temporary.unlink()
    write_json(a.run/'annotated-demo-attribution.json',dict(source=data['source'],
        changes='Excerpt, resized, frame-sampled, audio removed, YOLO11 boxes, track IDs and measurement overlays added',
        start_s=frames[0]['time_s'],end_s=frames[-1]['time_s'],license=data['source']['license']))
    print(out.resolve())


if __name__=='__main__':main()
