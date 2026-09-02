"""
许可证取消认证工具
功能：清除本地加密存储的许可证，实现机器解绑
"""
import sys
from pathlib import Path
from datetime import datetime

from client_auth import MachineFingerprint, SecureStorage, AuthManager


class DeactivationTool:
    """取消认证工具"""
    
    def __init__(self):
        self.fingerprint = MachineFingerprint.generate()
        self.storage = SecureStorage(self.fingerprint)
    
    def check_status(self) -> dict:
        """检查当前许可证状态"""
        license_data = self.storage.load()
        
        if not license_data:
            return {
                'has_license': False,
            }
        
        # 解析基本信息
        issued_at = license_data.get('issued_at', '未知')
        expires_at = license_data.get('expires_at')
        fingerprint = license_data.get('fingerprint', '未知')
        
        # 检查是否匹配当前机器
        if fingerprint != self.fingerprint:
            return {
                'has_license': True,
                'message': '警告：许可证属于其他机器（可能已迁移或复制）',
                'license_fingerprint': fingerprint,
                'current_fingerprint': self.fingerprint,
                'issued_at': issued_at,
                'expires_at': expires_at
            }
        
        # 检查是否过期
        if expires_at:
            try:
                from datetime import datetime
                exp = datetime.fromisoformat(expires_at)
                # 处理时区
                if exp.tzinfo:
                    exp = exp.replace(tzinfo=None)
                now = datetime.now()
                is_expired = now > exp
                days_left = (exp - now).days if not is_expired else 0
                
                return {
                    'has_license': True,
                    'is_expired': is_expired,
                    'message': f'{"已过期" if is_expired else "有效"}许可证（剩余{max(0, days_left)}天）',
                    'issued_at': issued_at,
                    'expires_at': expires_at,
                    'fingerprint': fingerprint
                }
            except:
                pass
        
        return {
            'has_license': True,
            'message': '有效许可证（永久或时间未知）',
            'issued_at': issued_at,
            'expires_at': expires_at,
            'fingerprint': fingerprint
        }
    
    def deactivate(self, force: bool = False) -> bool:
        """
        执行取消认证
        force: 是否强制清除（即使指纹不匹配）
        """
        status = self.check_status()
        
        if not status['has_license']:
            print("⚠️  当前机器未激活，无需取消")
            return False
        
        # 显示当前状态
        print("\n📋 当前许可证信息：")
        print(f"   机器指纹: {status.get('fingerprint', status.get('current_fingerprint', 'N/A'))}")
        if 'license_fingerprint' in status:
            print(f"   许可证指纹: {status['license_fingerprint']}")
        print(f"   状态: {status['message']}")
        if status.get('issued_at'):
            print(f"   签发时间: {status['issued_at']}")
        if status.get('expires_at'):
            print(f"   过期时间: {status['expires_at']}")
        
        # 指纹不匹配警告
        if 'license_fingerprint' in status and not force:
            print("\n⚠️  警告：许可证指纹与当前机器不匹配！")
            print("   这可能是：")
            print("   1. 许可证文件从其他机器复制过来")
            print("   2. 硬件发生变更（更换网卡/主板等）")
            print("   3. 系统重装导致机器标识变化")
            print("\n   使用 --force 强制清除，或联系管理员")
            return False
        
        # 确认操作
        if not force:
            confirm = input("\n⚠️  确定要取消认证吗？此操作将删除本地许可证 [y/N]: ").strip().lower()
            if confirm != 'y':
                print("❌ 操作已取消")
                return False
        
        # 执行清除
        try:
            self.storage.clear()
            print("\n✅ 取消认证成功！")
            print("   本地许可证已安全删除")
            print("   机器指纹:", self.fingerprint)
            print("   如需重新激活，请使用此指纹申请新许可证")
            return True
        except Exception as e:
            print(f"\n❌ 清除失败: {e}")
            return False
    
    def export_license_info(self, output_file: str = None) -> str:
        """导出当前许可证信息（用于迁移或申诉）"""
        license_data = self.storage.load()
        
        if not license_data:
            return "当前无许可证信息"
        
        info = f"""许可证信息导出
================
导出时间: {datetime.now().isoformat()}
当前机器指纹: {self.fingerprint}

存储的许可证数据:
- 指纹: {license_data.get('fingerprint', 'N/A')}
- 签发时间: {license_data.get('issued_at', 'N/A')}
- 过期时间: {license_data.get('expires_at', '永久')}
- 许可证代码前50字符: {license_data.get('license_code', 'N/A')[:50]}...

================
"""
        
        if output_file:
            try:
                Path(output_file).write_text(info)
                print(f"✅ 信息已导出到: {output_file}")
            except Exception as e:
                print(f"❌ 导出失败: {e}")
        
        return info


def interactive_mode():
    """交互模式"""
    print("=" * 60)
    print("        🔓 许可证取消认证工具")
    print("=" * 60)
    
    tool = DeactivationTool()
    
    while True:
        print(f"\n当前机器指纹: {tool.fingerprint}")
        print("\n请选择操作:")
        print("1. 查看许可证状态")
        print("2. 取消认证（删除许可证）")
        print("3. 导出许可证信息")
        print("4. 退出")
        
        choice = input("\n> ").strip()
        
        if choice == "1":
            status = tool.check_status()
            print(f"\n📊 状态: {status['message']}")
            
        elif choice == "2":
            tool.deactivate(force=False)
            
        elif choice == "3":
            filename = input("导出文件名（默认: license_info.txt）: ").strip()
            if not filename:
                filename = "license_info.txt"
            info = tool.export_license_info(filename)
            print("\n" + info)
            
        elif choice == "4":
            print("再见！")
            break
        else:
            print("无效选择")


def main():
    import argparse
    
    parser = argparse.ArgumentParser(description='许可证取消认证工具')
    parser.add_argument('--status', '-s', action='store_true', help='查看当前状态')
    parser.add_argument('--deactivate', '-d', action='store_true', help='执行取消认证')
    parser.add_argument('--force', '-f', action='store_true', help='强制模式（跳过确认和指纹检查）')
    parser.add_argument('--export', '-e', metavar='FILE', help='导出许可证信息到文件')
    parser.add_argument('--yes', '-y', action='store_true', help='自动确认（非交互模式）')
    
    args = parser.parse_args()
    
    tool = DeactivationTool()
    
    # 无参数时进入交互模式
    if not any([args.status, args.deactivate, args.export]):
        interactive_mode()
        return
    
    # 命令行模式
    if args.status:
        status = tool.check_status()
        print(f"状态: {status['message']}")
        if status['has_license']:
            print(f"指纹: {status.get('fingerprint', 'N/A')}")
            if status.get('issued_at'):
                print(f"签发: {status['issued_at']}")
            if status.get('expires_at'):
                print(f"过期: {status['expires_at']}")
        sys.exit(0 if status['has_license'] else 1)
    
    if args.export:
        info = tool.export_license_info(args.export)
        print(info)
        return
    
    if args.deactivate:
        if args.yes:
            result = tool.deactivate(force=args.force)
            sys.exit(0 if result else 1)
        else:
            tool.deactivate(force=args.force)


if __name__ == "__main__":
    main()