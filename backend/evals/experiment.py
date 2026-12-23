import asyncio, itertools
import httpx
from llama_index.core.node_parser import SentenceSplitter
from sqlalchemy import text
from app.db.session import AsyncSessionLocal
from evals.dataset import load_documents, load_questions, normalize
import json, math
DOCS=load_documents()
async def emb(c,t):
    r=await c.post("http://localhost:11434/api/embed",json={"model":"nomic-embed-text","input":t},timeout=600); return r.json()["embeddings"]
def cos(a,b): return sum(x*y for x,y in zip(a,b))/math.sqrt(sum(x*x for x in a)*sum(y*y for y in b))
AND="plainto_tsquery('english', :q)"
OR="replace(plainto_tsquery('english', :q)::text, '&', '|')::tsquery"
async def main():
    sp=SentenceSplitter(chunk_size=512,chunk_overlap=50)
    ch={d.id:[t for p in d.pages if p["text"].strip() for t in sp.split_text(p["text"])] for d in DOCS.values()}
    async with httpx.AsyncClient() as c, AsyncSessionLocal() as db:
        E={}
        for pre in ("","search_document: "):
            for k,v in ch.items(): E[pre!="",k]=await emb(c,[pre+t for t in v])
        for s in ("varied","templates"):
            qs=[q for q in load_questions(s) if q.answerable and not q.history]
            res={}
            for q in qs:
                texts=ch[q.document]; n=len(texts); ranks={}
                for pre in (False,True):
                    v=(await emb(c,[("search_query: " if pre else "")+q.question]))[0]
                    d=[cos(v,e) for e in E[pre,q.document]]
                    ranks["vec",pre]={i:r for r,i in enumerate(sorted(range(n),key=lambda i:-d[i]),1)}
                for name,sql in (("and",AND),("or",OR)):
                    for rk in ("ts_rank(w,qq)","ts_rank_cd(w,qq,1)"):
                        rows=(await db.execute(text(f"select i,{rk} s from (select o-1 i,to_tsvector('english',t) w from unnest(cast(:t as text[])) with ordinality x(t,o)) a, (select {sql} qq) b where w@@qq order by s desc,i"),{"t":texts,"q":q.question})).all()
                        ranks[name,rk]={r.i:k for k,r in enumerate(rows,1)}
                def score(parts,k=60):
                    f={}
                    for p in parts:
                        for i,r in ranks[p].items(): f[i]=f.get(i,0)+1/(k+r)
                    o=sorted(f,key=lambda i:(-f[i],i))
                    for m in range(1,9):
                        b=normalize(" ".join(texts[i] for i in o[:m]))
                        if all(normalize(g) in b for g in q.gold_quotes): return m
                    return 99
                combos={}
                for pre in (False,True):
                    combos[f"vec prefix={pre}"]=[("vec",pre)]
                    for name in ("and","or"):
                        for rk in ("ts_rank(w,qq)","ts_rank_cd(w,qq,1)"): combos[f"hybrid prefix={pre} {name} {rk}"]=[("vec",pre),(name,rk)]
                for name in ("and","or"): combos[f"words {name}"]=[(name,"ts_rank(w,qq)")]
                for k,v in combos.items(): res.setdefault(k,[]).append((score(v),q.id))
            print("==",s,len(qs))
            for k,v in res.items(): print(f"RES {k:48s}"," ".join(f"@{m}={sum(x<=m for x,_ in v)/len(v):.3f}" for m in (1,3,5,8)),"miss5:",[i for x,i in v if x>5][:9])
asyncio.run(main())
