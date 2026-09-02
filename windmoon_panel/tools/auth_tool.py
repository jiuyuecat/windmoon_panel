"""
增强版授权工具
新增：有效期设置、批量授权、结构化许可证生成
"""
import base64
import argparse
from pathlib import Path
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Optional, List

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding


@dataclass
class LicenseConfig:
    """许可证配置"""
    days_valid: Optional[int] = None  # None表示永久
    description: str = ""


class LicenseIssuer:
    """增强版许可证签发器"""
    
    def __init__(self, private_key_path: str):
        with open(private_key_path, 'rb') as f:
            self.private_key = serialization.load_pem_private_key(f.read(), password=None)
    
    def issue(self, machine_fingerprint: str, config: LicenseConfig) -> str:
        """
        签发许可证
        返回: JSON格式的许可证（包含签名和元数据）
        """
        # 计算过期时间
        expires_at = None
        if config.days_valid:
            expires_at = datetime.now() + timedelta(days=config.days_valid)
        
        # 构建签名内容: fingerprint|expires_at
        expires_str = expires_at.isoformat() if expires_at else "PERMANENT"
        payload = f"{machine_fingerprint}|{expires_str}"
        
        # 签名
        signature = self.private_key.sign(
            payload.encode(),
            padding.PKCS1v15(),
            hashes.SHA256()
        )
        
        # 构建完整许可证结构
        license_data = {
            'fingerprint': machine_fingerprint,
            'expires_at': expires_str,
            'issued_at': datetime.now().isoformat(),
            'signature': base64.b64encode(signature).decode(),
            'version': '2.0'
        }
        
        # 最终编码：Base64(JSON)
        license_code = base64.b64encode(
            json.dumps(license_data).encode()
        ).decode()
        
        return license_code
    
    def issue_simple(self, machine_fingerprint: str) -> str:
        """
        签发简单许可证（无有效期，向后兼容）
        """
        signature = self.private_key.sign(
            machine_fingerprint.encode(),
            padding.PKCS1v15(),
            hashes.SHA256()
        )
        return base64.b64encode(signature).decode()


def print_license_info(license_code: str):
    """打印许可证信息（用于验证）"""
    try:
        data = json.loads(base64.b64decode(license_code))
        print(f"\n📋 许可证信息:")
        print(f"   机器指纹: {data.get('fingerprint', 'N/A')}")
        print(f"   签发时间: {data.get('issued_at', 'N/A')}")
        print(f"   过期时间: {data.get('expires_at', '永久')}")
        print(f"   版本: {data.get('version', '1.0')}")
    except:
        print("   简单格式许可证（无元数据）")


def interactive_mode(issuer):
    """交互式授权"""
    print("=" * 60)
    print("        🔐 软件许可证授权工具 v2.0")
    print("           作者: @Xiaoliang")
    print("=" * 60)
    print("支持功能：")
    print("  • 永久授权")
    print("  • 限时授权（自定义天数）")
    print("  • 批量授权")
    print("=" * 60)
    
    while True:
        print("\n请选择操作:")
        print("1. 签发永久许可证")
        print("2. 签发限时许可证")
        print("3. 批量授权（从文件）")
        print("4. 验证许可证")
        print("5. 退出")
        
        choice = input("\n> ").strip()
        
        if choice == "1":
            issue_single(issuer, permanent=True)
        elif choice == "2":
            issue_single(issuer, permanent=False)
        elif choice == "3":
            batch_mode(issuer)
        elif choice == "4":
            verify_mode(issuer)
        elif choice == "5":
            print("再见！")
            break
        else:
            print("无效选择")


def issue_single(issuer: LicenseIssuer, permanent: bool):
    """签发单个许可证"""
    fingerprint = input("请输入机器指纹: ").strip().upper()
    
    # 验证格式
    if len(fingerprint) != 32 or not all(c in '0123456789ABCDEF' for c in fingerprint):
        print("❌ 错误：机器指纹应为32位十六进制字符")
        return
    
    config = LicenseConfig()
    
    if not permanent:
        days = input("有效期（天）: ").strip()
        try:
            config.days_valid = int(days)
            if config.days_valid <= 0:
                raise ValueError
        except ValueError:
            print("❌ 无效的天数")
            return
        config.description = f"{config.days_valid}天限时授权"
    else:
        config.description = "永久授权"
    
    # 签发
    license_code = issuer.issue(fingerprint, config)
    
    # 显示结果
    print("\n" + "=" * 60)
    print(f"✅ {config.description} - 签发成功")
    print("-" * 60)
    print(f"机器指纹: {fingerprint}")
    print(f"解锁码（请完整复制给用户）：")
    print("-" * 60)
    # 分行显示长字符串
    for i in range(0, len(license_code), 64):
        print(license_code[i:i+64])
    print("-" * 60)
    
    print_license_info(license_code)
    
    # 保存选项
    if input("\n保存到文件? (y/n): ").lower() == 'y':
        filename = f"license_{fingerprint[:8]}_{datetime.now().strftime('%Y%m%d')}.txt"
        content = f"""软件许可证
==================
机器指纹: {fingerprint}
授权类型: {config.description}
签发时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

解锁码:
{license_code}
==================
"""
        Path(filename).write_text(content)
        print(f"✅ 已保存到: {filename}")


def batch_mode(issuer: LicenseIssuer):
    """批量授权"""
    filepath = input("请输入包含机器指纹的文件路径: ").strip()
    
    try:
        with open(filepath) as f:
            lines = [l.strip() for l in f if l.strip()]
    except FileNotFoundError:
        print(f"❌ 文件不存在: {filepath}")
        return
    
    # 授权配置
    print(f"\n找到 {len(lines)} 个机器指纹")
    perm = input("永久授权? (y/n): ").lower() == 'y'
    
    days = None
    if not perm:
        days = int(input("有效期（天）: "))
    
    # 执行批量授权
    results = []
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    
    for i, fp in enumerate(lines, 1):
        fp = fp.upper()
        if len(fp) != 32:
            print(f"⚠️  跳过无效指纹 [{i}/{len(lines)}]: {fp[:20]}...")
            continue
        
        config = LicenseConfig(days_valid=days)
        code = issuer.issue(fp, config)
        
        results.append({
            'index': i,
            'fingerprint': fp,
            'license_code': code,
            'type': '永久' if perm else f'{days}天'
        })
        
        print(f"✅ 已授权 [{i}/{len(lines)}]: {fp[:16]}...")
    
    # 保存结果
    output_file = f"batch_licenses_{timestamp}.txt"
    with open(output_file, 'w') as f:
        f.write("批量授权结果\n")
        f.write(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write("=" * 60 + "\n\n")
        
        for r in results:
            f.write(f"[{r['index']}] {r['type']}授权\n")
            f.write(f"指纹: {r['fingerprint']}\n")
            f.write(f"解锁码: {r['license_code']}\n\n")
    
    print(f"\n📁 批量授权完成，结果保存至: {output_file}")


def verify_mode(issuer: LicenseIssuer):
    """验证许可证（需要公钥，这里只做结构检查）"""
    code = input("请输入解锁码: ").strip()
    try:
        print_license_info(code)
    except Exception as e:
        print(f"❌ 无效的许可证格式: {e}")


def main():
    parser = argparse.ArgumentParser(description='软件许可证授权工具 v2.0')
    parser.add_argument('--key', '-k', default='private_key.pem', help='私钥文件路径')
    parser.add_argument('--batch', '-b', help='批量授权模式（指定指纹文件）')
    parser.add_argument('--days', '-d', type=int, help='有效期天数')
    parser.add_argument('--fp', '-f', help='单个机器指纹（命令行模式）')
    
    args = parser.parse_args()
    
    # 初始化
    try:
        issuer = LicenseIssuer(args.key)
    except FileNotFoundError:
        print(f"❌ 找不到私钥文件: {args.key}")
        return
    
    # 命令行模式
    if args.fp:
        config = LicenseConfig(days_valid=args.days)
        code = issuer.issue(args.fp.upper(), config)
        print(code)
        return
    
    if args.batch:
        # 简化版批量模式
        with open(args.batch) as f:
            fingerprints = [l.strip() for l in f if l.strip()]
        
        config = LicenseConfig(days_valid=args.days)
        for fp in fingerprints:
            code = issuer.issue(fp.upper(), config)
            print(f"{fp}\t{code}")
        return
    
    # 交互模式
    interactive_mode(issuer)


if __name__ == "__main__":
    import json  # 延迟导入
    main()