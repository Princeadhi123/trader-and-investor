# Run it on a server

The engine then works day and night, also while your computer is off, and you open the dashboard from anywhere with your password. These steps are for [cPouta](https://pouta.csc.fi), and work the same on any other Ubuntu server from step 3 on.

**Only one engine may run.** Two would trade the same paper accounts in two different ways. Stop the one at home before you move the accounts. After `--pack` it does not start there any more, unless you say `python main.py --here`.

## 1. A key for signing in

On your computer. It asks for a password for the key: choose one.

```powershell
ssh-keygen -t ed25519 -f "$HOME\.ssh\trader"
```

```powershell
Get-Content "$HOME\.ssh\trader.pub"
```

The second command shows the public half, one line. Only this half leaves your computer.

## 2. The server, in cPouta

1. *Compute > Key Pairs > Import Public Key*: paste that line.
2. *Network > Security Groups > Create Security Group*, name it `trader`, then *Manage Rules > Add Rule*, three times:

   | Rule | Port | CIDR |
   |---|---|---|
   | SSH | 22 | your own address from <https://apps.csc.fi/myip>, followed by `/32` |
   | Custom TCP | 80 | `0.0.0.0/0` (for the certificate) |
   | Custom TCP | 443 | `0.0.0.0/0` (the dashboard) |

   Your address at home can change. If SSH stops answering one day, correct the first rule.
3. *Compute > Instances > Launch Instance*: boot from the image `Ubuntu-24.04`, flavor `standard.medium` (3 cores, 3.9 GB) or `standard.large` (4 cores, 7.8 GB), your key pair, the security groups `default` and `trader`.
4. *Actions > Associate Floating IP*. This is the server's address. Below it is `203.0.113.10`: put yours in its place.

A server that is only switched off still uses up billing units. *Shelve* stops that, and so does deleting it.

## 3. The program

On your computer, in the project folder. It sends what is saved in git, and never your keys or accounts:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\send.ps1 ubuntu@203.0.113.10 -Key "$HOME\.ssh\trader"
```

Then sign in to the server:

```powershell
ssh -i "$HOME\.ssh\trader" ubuntu@203.0.113.10
```

And there:

```bash
sudo apt update && sudo apt upgrade -y
```

```bash
sudo bash ~/stock-trader-and-investor/deploy/setup.sh https://203.0.113.10
```

It installs a web server with a free certificate, blocks people who guess passwords, and sets up the engine as a service. Let's Encrypt asks for your e-mail address and whether you accept its terms. The certificate renews itself; port 80 has to stay open for that.

## 4. Your keys

On your computer. It sends the Snowflake and Alpaca keys and your own settings from `backend\.env` straight to the server, and shows only their names:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\keys.ps1 ubuntu@203.0.113.10 -Key "$HOME\.ssh\trader"
```

Only your user on the server can read them, in `backend/.env`. If your Snowflake token is limited to certain addresses, allow the server's address there.

## 5. Your accounts

At home, close the engine's window first. Then, in the `backend` folder:

```powershell
python main.py --pack accounts.zip
```

```powershell
scp -i "$HOME\.ssh\trader" accounts.zip ubuntu@203.0.113.10:
```

On the server:

```bash
cd ~/stock-trader-and-investor/backend
```

```bash
venv/bin/python main.py --unpack ~/accounts.zip
```

```bash
venv/bin/python main.py --set-password
```

```bash
sudo systemctl enable --now trader
```

In this order: `--unpack` replaces everything there, also a password.

Open `https://203.0.113.10` and sign in. All positions, trades and prices are there. If something is wrong, the engine at home still has everything as it was.

## Later

- **Update:** save the change in git, build the dashboard (`npx vite build` in `frontend`), and run `deploy\send.ps1` again. It restarts the engine; plans and positions stay. If a file in `deploy` changed, run `setup.sh` again too.
- **What is it doing?** `systemctl status trader`, and `tail ~/stock-trader-and-investor/backend/data/engine.log`
- **Forgot the password:** `venv/bin/python main.py --set-password` chooses a new one and signs everybody out, at once.
- **Security updates** of Ubuntu install themselves. Now and then: `sudo apt update && sudo apt upgrade -y`, then `sudo reboot`. The engine starts again by itself.
- **Copies:** the server keeps one copy of the accounts for each day of the week in `backend/data/backups`, on the same disk. To have one at home: `scp -i "$HOME\.ssh\trader" "ubuntu@203.0.113.10:stock-trader-and-investor/backend/data/backups/*.db" .`

## Next to another program

A CSC project has a limited number of cores and addresses. If they are used up, the engine can share a server, such as the crypto bot's. It needs about 1.5 GB of free memory, 3 GB of disk and Ubuntu 24.04. This shows what a server has, and which ports are taken:

```bash
lsb_release -d; free -h; df -h /; sudo ss -ltnp
```

- In step 2 only add the rule for port 8443 to that server's security group.
- Leave out `sudo apt upgrade`: it can restart what the other program uses.
- In all other steps use that server's address, and your usual key for it. In step 3 and in the browser the address is `https://203.0.113.10:8443`.
- `setup.sh` looks first whether a port is taken, and then stops without changing anything. It leaves the other program's files alone.
- If the server has a certificate from Let's Encrypt for the same address, the engine uses it too, and port 80 stays with the other program. That also works if the other program runs in Docker, such as Research Radar.
- The engine runs as the same user as the other program. The service file keeps it from writing anywhere but into its own `data` folder, and stops the engine first if the server runs out of memory.
