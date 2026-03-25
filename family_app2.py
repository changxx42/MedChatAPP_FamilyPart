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

def create_tables_if_not_exist():
    """创建表（如果不存在）"""
    connection = conn()
    cursor = connection.cursor()
    
    try:
        # 创建 family_members 表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS family_members (
                id INT AUTO_INCREMENT PRIMARY KEY,
                user_id INT NOT NULL,
                member_id INT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, member_id)
            )
        ''')
        
        # 创建 family_invites 表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS family_invites (
                id INT AUTO_INCREMENT PRIMARY KEY,
                sender_id INT NOT NULL,
                receiver_id INT NOT NULL,
                status ENUM('pending', 'accepted', 'rejected') DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # 创建 notifications 表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS notifications (
                id INT AUTO_INCREMENT PRIMARY KEY,
                user_id INT NOT NULL,
                type VARCHAR(50),   -- invite / system / alert...
                message TEXT,
                data JSON,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_read BOOLEAN DEFAULT FALSE
            )
        ''')
        
        connection.commit()
        print("数据库表创建/检查完成")
        
    except Error as e:
        print(f"创建表时出错: {e}")
        connection.rollback()
    finally:
        cursor.close()
        connection.close()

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
# @app.get("/family/search_user/{username}")
# async def search_user(username: str):
#     try:
#         c = conn().cursor(dictionary=True)
#         c.execute("SELECT id, username, name, age FROM users WHERE username = %s", (username,))
#         r = c.fetchone()
#         if not r:
#             raise HTTPException(404, "未找到该用户")

#         r["name"] = mask_name(r["name"])
#         return r
#     finally:
#         c.close()

@app.get("/family/search_user/{username}")
async def search_user(username: str):

    try:
        conn = mysql.connector.connect(
            host="localhost",
            user="root",
            password="cxx10101",
            database="medchat"
        )
        c = conn.cursor(dictionary=True)

        c.execute(
            "SELECT id, username, name, age FROM users WHERE username = %s",
            (username,)
        )
        user = c.fetchone()

        if not user:
            return {"found": False}

        # 脱敏姓名
        name = user["name"]
        print("Original name:", name)
        if name and len(name) > 1:
            name = name[0] + "*"
        

        return {
            "found": True,
            "id": user["id"],
            "username": user["username"],
            "name": name,
            "age": user["age"]
        }

    except Exception as e:
        print("Search user error:", e)
        raise HTTPException(status_code=500, detail="数据库查询失败")

    finally:
        try:
            c.close()
        except:
            pass
        
        try:
            conn.close()
        except:
            pass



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

        # # 脱敏
        # for m in members:
        #     m["name"] = mask_name(m["name"])

                # 添加调试日志
        print(f"返回家庭成员数据: {members}")

        return members

    except Exception as e:
        print(f"获取家庭成员失败: {e}")
        raise HTTPException(500, "获取家庭成员失败")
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
# @app.get("/notifications/{user_id}")
# async def notifications(user_id: int):

#     connection = conn()
#     cursor = connection.cursor(dictionary=True)

#     try:
#         cursor.execute("SELECT * FROM notifications WHERE user_id = %s ORDER BY created_at DESC", (user_id,))
#         return cursor.fetchall()

#     finally:
#         cursor.close()
#         connection.close()



# @app.get("/family/notifications/{user_id}")
# async def notifications(user_id: int):

#     connection = conn()
#     cursor = connection.cursor(dictionary=True)

#     try:
#         cursor.execute(
#             "SELECT * FROM notifications WHERE user_id = %s ORDER BY created_at DESC",
#             (user_id,)
#         )
#         return cursor.fetchall()

#     finally:
#         cursor.close()
#         connection.close()

# ---------- API：获取通知 ----------
@app.get("/family/notifications/{user_id}")
async def notifications(user_id: int):
    connection = conn()
    cursor = connection.cursor(dictionary=True)

    try:
        # 先获取所有邀请通知
        cursor.execute("""
            SELECT * FROM notifications 
            WHERE user_id = %s AND type = 'invite' 
            ORDER BY created_at DESC
        """, (user_id,))
        
        notifications = cursor.fetchall()
        result = []
        
        for notif in notifications:
            # 解析data字段
            data_str = notif['data']
            import json
            data_obj = json.loads(data_str) if isinstance(data_str, str) else data_str
            
            invite_id = data_obj.get('invite_id')
            sender_id = data_obj.get('sender_id')
            
            if invite_id and sender_id:
                # 查询发送者信息
                cursor.execute("""
                    SELECT username, name, age FROM users WHERE id = %s
                """, (sender_id,))
                sender = cursor.fetchone()
                
                if sender:
                    # 姓名脱敏
                    name = sender['name']
                    if name and len(name) > 1:
                        name = name[0] + "*"
                    else:
                        name = name or "未知用户"
                    
                    result.append({
                        "invite_id": invite_id,
                        # "invite_id": user_id,
                        "username": sender['username'],
                        "name": name,
                        "age": sender['age'] or 0
                    })
        
        return result

    except Exception as e:
        print(f"获取通知失败: {e}")
        raise HTTPException(status_code=500, detail="获取通知失败")
    finally:
        cursor.close()
        connection.close()


# 应用启动时创建表
@app.on_event("startup")
async def startup_event():
    create_tables_if_not_exist()


if __name__ == "__main__":
    import uvicorn
    # 在启动前先创建表
    create_tables_if_not_exist()
    uvicorn.run(app, host="0.0.0.0", port=8003)