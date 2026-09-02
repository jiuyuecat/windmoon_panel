"""
增强版客户端认证库 - 修复有效期解析Bug
"""
import hashlib
import platform
import uuid
import json
import base64
import os
from pathlib import Path
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Optional, Tuple

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidSignature


@dataclass
class AuthResult:
    valid: bool
    fingerprint: str
    message: str
    expires_at: Optional[datetime] = None
    days_left: Optional[int] = None


class MachineFingerprint:
    @staticmethod
    def get_hardware_info() -> dict:
        return {
            'processor': platform.processor(),
            'machine': platform.machine(),
            'system': platform.system(),
            'platform': platform.platform(),
            'node': platform.node(),
            'uuid': uuid.getnode(),
            'python_version': platform.python_version(),
            'architecture': platform.architecture(),
        }
    
    @classmethod
    def generate(cls) -> str:
        hw_info = cls.get_hardware_info()
        sorted_info = json.dumps(hw_info, sort_keys=True, separators=(',', ':'))
        return hashlib.sha256(sorted_info.encode()).hexdigest()[:32].upper()


class SecureStorage:
    def __init__(self, machine_fingerprint: str):
        self.key = hashlib.sha256(machine_fingerprint.encode()).digest()
        self.machine_fingerprint = machine_fingerprint
        self._file_path = Path.home() / ".myapp_license.enc"
    
    def _get_checksum_file(self) -> Path:
        return Path.home() / ".myapp_license.chk"
    
    def save(self, data: dict) -> bool:
        try:
            plaintext = json.dumps(data).encode()
            aesgcm = AESGCM(self.key)
            nonce = os.urandom(12)
            ciphertext = aesgcm.encrypt(nonce, plaintext, None)
            
            bundle = nonce + ciphertext
            self._file_path.write_bytes(bundle)
            
            # 校验和包含机器指纹+密文
            checksum = hashlib.sha256(
                self.machine_fingerprint.encode() + ciphertext
            ).hexdigest()
            self._get_checksum_file().write_text(checksum)
            
            return True
        except Exception as e:
            print(f"保存失败: {e}")
            return False
    
    def load(self) -> Optional[dict]:
        try:
            if not self._file_path.exists():
                return None
            
            bundle = self._file_path.read_bytes()
            nonce = bundle[:12]
            ciphertext = bundle[12:]
            
            # 验证校验和
            if self._get_checksum_file().exists():
                expected = hashlib.sha256(
                    self.machine_fingerprint.encode() + ciphertext
                ).hexdigest()
                if self._get_checksum_file().read_text().strip() != expected:
                    print("警告：许可证文件可能被篡改")
                    return None
            
            aesgcm = AESGCM(self.key)
            plaintext = aesgcm.decrypt(nonce, ciphertext, None)
            data = json.loads(plaintext.decode())
            
            if data.get('fingerprint') != self.machine_fingerprint:
                print("许可证与当前机器不匹配")
                return None
            
            return data
        except Exception:
            return None
    
    def clear(self):
        for f in [self._file_path, self._get_checksum_file()]:
            if f.exists():
                f.unlink()


class LicenseVerifier:
    """修复版：正确解析有效期"""
    
    def __init__(self, public_key_pem: str):
        self.public_key = serialization.load_pem_public_key(
            public_key_pem.encode()
        )
    
    def verify_license(self, machine_fingerprint: str, license_code: str) -> Tuple[bool, Optional[datetime]]:
        """
        验证许可证，返回(是否有效, 过期时间)
        """
        try:
            decoded = base64.b64decode(license_code)
            
            # 尝试新版JSON格式
            try:
                data = json.loads(decoded.decode('utf-8'))
                if isinstance(data, dict) and 'signature' in data:
                    return self._verify_structured(data, machine_fingerprint)
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass
            
            # 旧版纯签名格式（永久）
            try:
                self.public_key.verify(
                    decoded,
                    machine_fingerprint.encode(),
                    padding.PKCS1v15(),
                    hashes.SHA256()
                )
                return True, None
            except InvalidSignature:
                return False, None
                
        except Exception as e:
            return False, None
    
    def _verify_structured(self, data: dict, expected_fp: str) -> Tuple[bool, Optional[datetime]]:
        """验证结构化数据"""
        try:
            if data.get('fingerprint') != expected_fp:
                return False, None
            
            expires_str = data.get('expires_at', 'PERMANENT')
            payload = f"{data['fingerprint']}|{expires_str}"
            
            signature = base64.b64decode(data['signature'])
            self.public_key.verify(
                signature,
                payload.encode(),
                padding.PKCS1v15(),
                hashes.SHA256()
            )
            
            if expires_str == 'PERMANENT':
                return True, None
            
            expires_at = datetime.fromisoformat(expires_str)
            
            # 检查时区问题：如果expires_at没有时区，假设为本地时间
            now = datetime.now()
            if expires_at.tzinfo is not None and now.tzinfo is None:
                # 简单处理：去除时区
                expires_at = expires_at.replace(tzinfo=None)
            
            if now > expires_at:
                return False, expires_at
            
            return True, expires_at
            
        except Exception as e:
            print(f"验证结构失败: {e}")
            return False, None


class AuthManager:
    def __init__(self, public_key_pem: str):
        self.verifier = LicenseVerifier(public_key_pem)
        self.fingerprint = MachineFingerprint.generate()
        self.storage = SecureStorage(self.fingerprint)
    
    def check_auth(self) -> AuthResult:
        license_data = self.storage.load()
        
        if not license_data:
            return AuthResult(
                valid=False,
                fingerprint=self.fingerprint,
                message="未找到许可证，请先激活"
            )
        
        license_code = license_data.get('license_code')
        is_valid, expires_at = self.verifier.verify_license(self.fingerprint, license_code)
        
        if not is_valid:
            # 检查是否过期
            stored_expires_str = license_data.get('expires_at')
            if stored_expires_str:
                stored_expires = datetime.fromisoformat(stored_expires_str)
                # 处理时区
                if stored_expires.tzinfo:
                    stored_expires = stored_expires.replace(tzinfo=None)
                
                if datetime.now() > stored_expires:
                    return AuthResult(
                        valid=False,
                        fingerprint=self.fingerprint,
                        message=f"许可证已过期（{stored_expires.strftime('%Y-%m-%d')}）",
                        expires_at=stored_expires,
                        days_left=0
                    )
            
            return AuthResult(
                valid=False,
                fingerprint=self.fingerprint,
                message="许可证无效或已损坏"
            )
        
        if expires_at:
            days_left = (expires_at - datetime.now()).days
            return AuthResult(
                valid=True,
                fingerprint=self.fingerprint,
                message=f"认证成功，剩余 {max(0, days_left)} 天",
                expires_at=expires_at,
                days_left=max(0, days_left)
            )
        
        return AuthResult(
            valid=True,
            fingerprint=self.fingerprint,
            message="认证成功（永久许可证）",
            expires_at=None,
            days_left=None
        )
    
    def activate(self, license_code: str) -> AuthResult:
        """激活（过期时间从license_code中自动提取）"""
        is_valid, parsed_expires = self.verifier.verify_license(self.fingerprint, license_code)
        
        if not is_valid:
            return AuthResult(
                valid=False,
                fingerprint=self.fingerprint,
                message="激活失败：无效的解锁码或已过期"
            )
        
        data = {
            'license_code': license_code,
            'fingerprint': self.fingerprint,
            'issued_at': datetime.now().isoformat(),
            'expires_at': parsed_expires.isoformat() if parsed_expires else None
        }
        
        if self.storage.save(data):
            if parsed_expires:
                days_left = (parsed_expires - datetime.now()).days
                return AuthResult(
                    valid=True,
                    fingerprint=self.fingerprint,
                    message=f"激活成功，有效期至 {parsed_expires.strftime('%Y-%m-%d')}",
                    expires_at=parsed_expires,
                    days_left=max(0, days_left)
                )
            else:
                return AuthResult(
                    valid=True,
                    fingerprint=self.fingerprint,
                    message="激活成功（永久授权）",
                    expires_at=None,
                    days_left=None
                )
        else:
            return AuthResult(
                valid=False,
                fingerprint=self.fingerprint,
                message="激活失败：保存许可证出错"
            )
    
    def get_fingerprint(self) -> str:
        return self.fingerprint


# 使用示例
def demo_usage():
    # 替换为你的实际公钥
    PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAtgXn6ut7K4hpasdBWs97
ChvHcKXvvx5Wewkp2Ms5pg9XxQFedt/8rAcUrdzo+jD1pY0VzA33T9WR1igP7h0F
gAGxRJQsSqGDfZ52p0jF2GH515UB52eWTle4Uq27jAFqSj4tRk6YqarCxae3iq46
Vy6qXkQZFdfp9PgHquHMLA8VzZfCyxdvBZxFnWlIy6BJ3yCOLRf2QgRXXJRZ2VA+
zz5dJNWDrqUbpp+/DDoeya68iC2E4OOMNsUlM6pufA8ubRj9ZcmXP/K7r/pobgy5
I+IqCSHPIePCDY6fzH5AXEcfNmAQuNCA33FJu4WU2ls36181THsH3Q/+Dw8KVYfv
PwIDAQAB
-----END PUBLIC KEY-----"""
    
    auth = AuthManager(PUBLIC_KEY)
    
    print(f"🔐 机器指纹: {auth.get_fingerprint()}")
    print("请将此指纹发送给管理员获取解锁码\n")
    
    result = auth.check_auth()
    print(f"状态: {result.message}")
    
    if not result.valid:
        code = input("请输入解锁码: ").strip()
        result = auth.activate(code)
        print(f"\n激活结果: {result.message}")
        if result.expires_at:
            print(f"到期时间: {result.expires_at.strftime('%Y-%m-%d %H:%M')}")
            print(f"剩余天数: {result.days_left}")
    else:
        print(f"✅ 授权有效")


if __name__ == "__main__":
    demo_usage()