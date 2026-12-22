"""TornierService v1 / TornierUpdate v1 的本地适配层。

框架见 git@github.com:DWTornier/TornierService.git：
  client/tornier-service.js  → tornier_service.py（Python 移植，事件契约相同）
  server/route.js + schema.sql → local_host.py（本地 Pages Functions 适配器）
  update/contract.md → update_plane.py（清单 / 校验 / 原子替换 / 回滚）
"""
