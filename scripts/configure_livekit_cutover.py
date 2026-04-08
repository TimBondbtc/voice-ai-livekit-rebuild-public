from __future__ import annotations

import argparse
import asyncio
import json

from livekit import api
from livekit.protocol import agent_dispatch, room, sip


async def _find_trunk(
    lkapi: api.LiveKitAPI,
    *,
    phone_number: str,
    trunk_name: str,
) -> sip.SIPInboundTrunkInfo | None:
    response = await lkapi.sip.list_inbound_trunk(sip.ListSIPInboundTrunkRequest())
    for item in response.items:
        if phone_number in item.numbers or item.name == trunk_name:
            return item
    return None


async def _find_dispatch_rule(
    lkapi: api.LiveKitAPI,
    *,
    trunk_id: str,
    dispatch_name: str,
) -> sip.SIPDispatchRuleInfo | None:
    response = await lkapi.sip.list_dispatch_rule(sip.ListSIPDispatchRuleRequest())
    for item in response.items:
        if trunk_id in item.trunk_ids or item.name == dispatch_name:
            return item
    return None


def _build_rule(*, room_prefix: str, agent_name: str) -> sip.SIPDispatchRule:
    return sip.SIPDispatchRule(
        dispatch_rule_individual=sip.SIPDispatchRuleIndividual(
            room_prefix=room_prefix,
            pin="",
            no_randomness=False,
        )
    )


def _build_room_config(*, agent_name: str) -> room.RoomConfiguration:
    return room.RoomConfiguration(
        agents=[agent_dispatch.RoomAgentDispatch(agent_name=agent_name, metadata="")]
    )


async def main() -> None:
    parser = argparse.ArgumentParser(description="Create or update the LiveKit cutover inbound trunk and dispatch rule.")
    parser.add_argument("--livekit-url", required=True)
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--api-secret", required=True)
    parser.add_argument("--phone-number", required=True)
    parser.add_argument("--trunk-name", required=True)
    parser.add_argument("--dispatch-name", required=True)
    parser.add_argument("--room-prefix", required=True)
    parser.add_argument("--agent-name", required=True)
    parser.add_argument("--allowed-address", action="append", default=["0.0.0.0/0"])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    async with api.LiveKitAPI(
        url=args.livekit_url,
        api_key=args.api_key,
        api_secret=args.api_secret,
    ) as lkapi:
        trunk = await _find_trunk(lkapi, phone_number=args.phone_number, trunk_name=args.trunk_name)
        if trunk is None:
            trunk_payload = sip.SIPInboundTrunkInfo(
                name=args.trunk_name,
                numbers=[args.phone_number],
                allowed_addresses=args.allowed_address,
            )
            if args.dry_run:
                print(json.dumps({"action": "create_trunk", "name": args.trunk_name, "number": args.phone_number}))
                return
            trunk = await lkapi.sip.create_inbound_trunk(
                sip.CreateSIPInboundTrunkRequest(trunk=trunk_payload)
            )
        else:
            if not args.dry_run:
                trunk = await lkapi.sip.update_inbound_trunk_fields(
                    trunk.sip_trunk_id,
                    numbers=[args.phone_number],
                    allowed_addresses=args.allowed_address,
                    name=args.trunk_name,
                )

        rule = await _find_dispatch_rule(
            lkapi,
            trunk_id=trunk.sip_trunk_id,
            dispatch_name=args.dispatch_name,
        )
        dispatch_rule = _build_rule(room_prefix=args.room_prefix, agent_name=args.agent_name)
        room_config = _build_room_config(agent_name=args.agent_name)
        if rule is None:
            if args.dry_run:
                print(json.dumps({"action": "create_dispatch_rule", "trunk_id": trunk.sip_trunk_id, "name": args.dispatch_name}))
                return
            rule = await lkapi.sip.create_dispatch_rule(
                sip.CreateSIPDispatchRuleRequest(
                    name=args.dispatch_name,
                    trunk_ids=[trunk.sip_trunk_id],
                    rule=dispatch_rule,
                    room_config=room_config,
                )
            )
        else:
            if not args.dry_run:
                rule = await lkapi.sip.update_dispatch_rule(
                    rule.sip_dispatch_rule_id,
                    sip.SIPDispatchRuleInfo(
                        sip_dispatch_rule_id=rule.sip_dispatch_rule_id,
                        name=args.dispatch_name,
                        trunk_ids=[trunk.sip_trunk_id],
                        rule=dispatch_rule,
                        room_config=room_config,
                    ),
                )

        print(
            json.dumps(
                {
                    "trunk_id": trunk.sip_trunk_id,
                    "trunk_name": trunk.name,
                    "numbers": list(trunk.numbers),
                    "dispatch_rule_id": rule.sip_dispatch_rule_id,
                    "dispatch_rule_name": rule.name,
                    "room_prefix": args.room_prefix,
                    "agent_name": args.agent_name,
                },
                ensure_ascii=True,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
