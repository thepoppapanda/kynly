import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import review_workspace as workspace
import job_queue as queue


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        server=workspace.make_server(self.root,0)
        self.server=server
        self.thread=threading.Thread(target=server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.url="http://"+server.host_header
        page=self.request("/")[1].decode()
        self.token=re.search(r'content="([^"]+)"',page[page.index('name="kynly-workspace-token"'):]).group(1)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def request(self,path,body=None,headers=None,auth=False):
        headers=dict(headers or {})
        if auth:
            headers["X-Kynly-Workspace"]=self.token
        if body is not None:
            headers.setdefault("Content-Type","application/json")
        request=urllib.request.Request(self.url+path,
            data=None if body is None else json.dumps(body).encode(),headers=headers)
        try:
            with urllib.request.urlopen(request,timeout=5) as response:
                return response.status,response.read()
        except urllib.error.HTTPError as error:
            return error.code,error.read()

    def post(self,path,body):
        return self.request(path,body,headers={"Origin":self.url},auth=True)

    def submit(self,key="first",prompt="Independent prompt"):
        status,body=self.post("/api/jobs",{"prompt":prompt,"request_key":key,"independent_content":True})
        self.assertEqual(status,200)
        return json.loads(body)

    def test_security_boundaries(self):
        self.assertEqual(self.request("/api/jobs")[0],403)
        self.assertEqual(self.request("/",headers={"Host":"other.example"})[0],403)
        self.assertEqual(self.request("/",headers={"Sec-Fetch-Site":"cross-site"})[0],403)
        self.assertEqual(self.request("/api/jobs",{},headers={"Origin":"https://other.example"},auth=True)[0],403)
        self.assertEqual(self.request("/api/jobs",{},auth=True)[0],403)
        self.assertEqual(self.request("/workspace.js")[0],200)
        self.assertEqual(self.request("/workspace.css")[0],200)
        self.assertEqual(self.request("/api/jobs/../../data",auth=True)[0],404)

    def test_admission_idempotency_and_cancel(self):
        self.assertEqual(self.post("/api/jobs",{"prompt":"x","request_key":"bad","independent_content":False})[0],400)
        self.assertEqual(self.post("/api/jobs",{"prompt":"x","request_key":"bad","independent_content":True,"command":"shell"})[0],400)
        job=self.submit()
        self.assertEqual(job["job_id"],self.submit()["job_id"])
        self.assertEqual(self.post("/api/jobs",{"prompt":"changed","request_key":"first","independent_content":True})[0],400)
        self.assertEqual(job["status"],"queued")
        data=json.loads(self.request("/api/jobs/"+job["job_id"],auth=True)[1])
        self.assertEqual(data["original"],"Independent prompt")
        self.assertEqual(data["progress"]["calls"],[])
        self.assertEqual(self.post("/api/jobs/"+job["job_id"]+"/cancel",{})[0],200)
        self.assertEqual(queue.inspect(self.root,job["job_id"])["status"],"cancelled")

    def test_normal_jobs_not_listed_or_mutated(self):
        other=queue.submit(self.root,"tests",30,"docker")
        self.assertEqual(json.loads(self.request("/api/jobs",auth=True)[1])["jobs"],[])
        self.assertEqual(self.request("/api/jobs/"+other["job_id"],auth=True)[0],404)
        self.assertEqual(self.post("/api/jobs/"+other["job_id"]+"/cancel",{})[0],404)
        self.assertEqual(queue.inspect(self.root,other["job_id"])["status"],"queued")

    def test_completed_advisory_report_and_metadata(self):
        job=self.submit()
        jid=job["job_id"]
        directory=self.root/"runs"/jid
        directory.mkdir(parents=True)
        queue.save_json(directory/"progress.json",{"calls":[{"stage":"specification","status":"returned"}]})
        queue.save_json(directory/"result.json",{"status":"passed","review_status":"author_clarification_required",
                        "ready_for_human_review":False,"cleanup":{"exit_code":0},"report":str(directory/"review.json")})
        queue.save_json(directory/"review.json",{"status":"human_review_required","final_prompt":"Candidate",
                        "question_ledger":[{"id":"Q1","question":"Clarify scope"}],
                        "final_audit":{"resolutions":[{"id":"Q1","status":"open"}]},"call_trace":["private diagnostic"]})
        with queue.database(self.root) as db:
            with db:
                db.execute("UPDATE jobs SET status='passed' WHERE job_id=?",(jid,))
        data=json.loads(self.request("/api/jobs/"+jid,auth=True)[1])
        self.assertEqual(data["job"]["status"],"passed")
        self.assertFalse(data["progress"]["ready_for_human_review"])
        self.assertEqual(data["report"]["question_ledger"][0]["id"],"Q1")
        self.assertNotIn("call_trace",data["report"])

    def test_running_job_cannot_be_cancelled_from_workspace(self):
        job=self.submit()
        with queue.database(self.root) as db:
            with db:
                db.execute("UPDATE jobs SET status='running' WHERE job_id=?",(job["job_id"],))
        self.assertEqual(self.post("/api/jobs/"+job["job_id"]+"/cancel",{})[0],400)
        self.assertEqual(queue.inspect(self.root,job["job_id"])["status"],"running")


if __name__=="__main__":
    unittest.main()
