#!/usr/bin/env bash
# 在 WSL 的 Ubuntu-24.04 中做的系统级准备（以 root 运行一次）。
# - 创建普通用户 student（带 sudo 免密，方便课程实验）
# - 设成 WSL 默认登录用户
# - apt / pip 换成国内镜像（pmirrors 那个源已失效，改用 tuna）
# - 安装 python3-venv / python3-pip / curl
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

echo "==== 1. 创建用户 student ===="
if ! id -u student >/dev/null 2>&1; then
    useradd -m -s /bin/bash -G sudo student
    echo "created user: student"
else
    echo "user student already exists"
fi
echo 'student ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/student
chmod 0440 /etc/sudoers.d/student

echo "==== 2. 配置 WSL 默认用户 ===="
if ! grep -q '^\[user\]' /etc/wsl.conf 2>/dev/null; then
    printf '\n[user]\ndefault=student\n' >> /etc/wsl.conf
fi
cat /etc/wsl.conf

echo "==== 3. apt 换源（tuna）===="
if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then
    sed -i \
        -e 's|http://archive.ubuntu.com/ubuntu|https://mirrors.tuna.tsinghua.edu.cn/ubuntu|g' \
        -e 's|http://security.ubuntu.com/ubuntu|https://mirrors.tuna.tsinghua.edu.cn/ubuntu|g' \
        /etc/apt/sources.list.d/ubuntu.sources
fi
if [ -f /etc/apt/sources.list ]; then
    sed -i \
        -e 's|http://archive.ubuntu.com/ubuntu|https://mirrors.tuna.tsinghua.edu.cn/ubuntu|g' \
        -e 's|http://security.ubuntu.com/ubuntu|https://mirrors.tuna.tsinghua.edu.cn/ubuntu|g' \
        /etc/apt/sources.list
fi
grep -hE '^(URIs|deb )' /etc/apt/sources.list /etc/apt/sources.list.d/*.sources 2>/dev/null | head -5

echo "==== 4. 安装基础包 ===="
apt-get update
apt-get install -y --no-install-recommends \
    python3-venv python3-pip curl ca-certificates unzip

echo "==== 5. pip / HF 镜像 ===="
cat > /etc/pip.conf <<'EOF'
[global]
index-url = https://pypi.tuna.tsinghua.edu.cn/simple
timeout = 60
EOF
if ! grep -q HF_ENDPOINT /etc/environment 2>/dev/null; then
    echo 'HF_ENDPOINT=https://hf-mirror.com' >> /etc/environment
fi

echo "==== 6. 结果 ===="
python3 --version
id student
cat /etc/pip.conf
echo "ROOT PROVISION DONE"
