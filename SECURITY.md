# Security

AIRA controls the system she runs on, so a flaw in AIRUX matters. If you find one, please report it
privately through GitHub's
[private vulnerability reporting](https://github.com/Absurd28/AIRUX_OS/security/advisories/new)
(the **Security** tab → **Report a vulnerability**) rather than in a public issue.

Examples of what to report this way:

- a way to make AIRA run a risky action (delete, overwrite, install, root, network changes, sending
  anything off the machine) without the user's confirmation, or to get around the permission broker;
- a way for another user, a web page, a file or a document to give AIRA instructions she acts on;
- a way to read or change the encrypted memory vault without the user's login;
- a way to gain root through AIRUX's services, polkit rules or helpers (AIRUX Drivers, Task Manager,
  NEOX VPN);
- a way to pair with or control a PC through `airox-connectd` without the user allowing it on the PC.

Include the AIRUX version (`cat /etc/os-release`, `dpkg -s aira | grep Version`), the steps, and what
an attacker gains. Phagos has its own repository and policy:
[Absurd28/Phagos_Antivirus](https://github.com/Absurd28/Phagos_Antivirus/blob/main/SECURITY.md).
