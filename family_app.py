'''

CREATE TABLE family_members (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    member_id INT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, member_id)
);

CREATE TABLE family_invites (
    id INT AUTO_INCREMENT PRIMARY KEY,
    sender_id INT NOT NULL,
    receiver_id INT NOT NULL,
    status ENUM('pending', 'accepted', 'rejected') DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE notifications (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    type VARCHAR(50),   -- invite / system / alert...
    message TEXT,
    data JSON,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_read BOOLEAN DEFAULT FALSE
);


'''

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import mysql.connector
from mysql.connector import Error
from typing import Optional, List

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

db = {
    "host": "localhost",
    "user": "root",
    "password": "cxx10101",
    "database": "medchat"
}

def conn():
    return mysql.connector.connect(**db)


# ---------- 数据模型 ----------
class InviteRequest(BaseModel):
    sender_id: int
    target_username: str

class InviteResponse(BaseModel):
    invite_id: int
    status: str


# ---------- 工具函数 ----------
def mask_name(name: str):
    if not name:
        return ""
    return name[0] + "*"


# ---------- API：查找用户（用于邀请前确认） ----------
@app.get("/family/search_user/{username}")
async def search_user(username: str):
    try:
        c = conn().cursor(dictionary=True)
        c.execute("SELECT id, username, name, age FROM users WHERE username = %s", (username,))
        r = c.fetchone()
        if not r:
            raise HTTPException(404, "未找到该用户")

        r["name"] = mask_name(r["name"])
        return r
    finally:
        c.close()


# ---------- API：发送家庭邀请 ----------
@app.post("/family/send_invite")
async def send_invite(req: InviteRequest):

    connection = conn()
    cursor = connection.cursor()

    try:
        # 查询目标用户
        cursor.execute("SELECT id FROM users WHERE username = %s", (req.target_username,))
        target = cursor.fetchone()
        if not target:
            raise HTTPException(404, "要邀请的用户不存在")
        receiver_id = target[0]

        # 检查是否已在家庭中
        cursor.execute("""
            SELECT id FROM family_members
            WHERE user_id = %s AND member_id = %s
        """, (req.sender_id, receiver_id))
        if cursor.fetchone():
            raise HTTPException(400, "对方已是家庭成员")

        # 创建邀请
        cursor.execute("""
            INSERT INTO family_invites (sender_id, receiver_id)
            VALUES (%s, %s)
        """, (req.sender_id, receiver_id))
        connection.commit()
        invite_id = cursor.lastrowid

        # 创建通知
        cursor.execute("""
            INSERT INTO notifications (user_id, type, message, data)
            VALUES (%s, 'invite', %s, JSON_OBJECT('invite_id', %s, 'sender_id', %s))
        """, (receiver_id, "你收到一个新的家庭邀请", invite_id, req.sender_id))
        connection.commit()

        return {"invite_id": invite_id, "status": "pending"}

    except Error as e:
        raise HTTPException(500, f"数据库错误: {e}")

    finally:
        cursor.close()
        connection.close()


# ---------- API：处理邀请 ----------
@app.post("/family/respond_invite/{invite_id}")
async def respond_invite(invite_id: int, accept: bool):

    connection = conn()
    cursor = connection.cursor(dictionary=True)

    try:
        cursor.execute("SELECT * FROM family_invites WHERE id = %s", (invite_id,))
        invite = cursor.fetchone()
        if not invite:
            raise HTTPException(404, "邀请不存在")

        if invite["status"] != "pending":
            raise HTTPException(400, "邀请已处理")

        # 更新状态
        new_status = "accepted" if accept else "rejected"
        cursor.execute("UPDATE family_invites SET status=%s WHERE id=%s", (new_status, invite_id))

        if accept:
            # 双向加入关系
            cursor.execute("INSERT INTO family_members (user_id, member_id) VALUES (%s, %s)",
                           (invite["sender_id"], invite["receiver_id"]))
            cursor.execute("INSERT INTO family_members (user_id, member_id) VALUES (%s, %s)",
                           (invite["receiver_id"], invite["sender_id"]))

        connection.commit()
        return {"status": new_status}

    finally:
        cursor.close()
        connection.close()


# ---------- API：获取家庭成员（分页） ----------
@app.get("/family/list/{user_id}")
async def family_list(user_id: int, page: int = 1, size: int = 20):

    offset = (page - 1) * size

    connection = conn()
    cursor = connection.cursor(dictionary=True)

    try:
        cursor.execute("""
            SELECT u.id, u.username, u.name, u.age, u.gender
            FROM family_members fm
            JOIN users u ON fm.member_id = u.id
            WHERE fm.user_id = %s
            LIMIT %s OFFSET %s
        """, (user_id, size, offset))

        members = cursor.fetchall()

        # 脱敏
        for m in members:
            m["name"] = mask_name(m["name"])

        return members

    finally:
        cursor.close()
        connection.close()


# ---------- API：删除家庭成员 ----------
@app.delete("/family/remove/{user_id}/{member_id}")
async def remove_family_member(user_id: int, member_id: int):

    connection = conn()
    cursor = connection.cursor()

    try:
        cursor.execute("DELETE FROM family_members WHERE user_id = %s AND member_id = %s",
                       (user_id, member_id))
        cursor.execute("DELETE FROM family_members WHERE user_id = %s AND member_id = %s",
                       (member_id, user_id))

        connection.commit()
        return {"message": "删除成功"}

    finally:
        cursor.close()
        connection.close()


# ---------- API：获取通知 ----------
@app.get("/notifications/{user_id}")
async def notifications(user_id: int):

    connection = conn()
    cursor = connection.cursor(dictionary=True)

    try:
        cursor.execute("SELECT * FROM notifications WHERE user_id = %s ORDER BY created_at DESC", (user_id,))
        return cursor.fetchall()

    finally:
        cursor.close()
        connection.close()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8003)


