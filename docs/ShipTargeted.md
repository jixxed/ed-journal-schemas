# ShipTargeted

--8<-- "gen/page_fragments/ShipTargeted.md"

---

## Scan Stages

As a ship gets scanned, additional information is added to the scan over time. Use the tabs below to see examples for each scan stage

=== "Scan Stage 0"

    Stage 0 only contains the ship type. It is the state of information you get when quickly switching between targets

    ``` json
    {
        "timestamp": "2026-12-12T11:42:47Z",
        "event": "ShipTargeted",
        "TargetLocked": true,
        "Ship": "diamondbackxl",
        "Ship_Localised": "Diamondback Explorer",
        "ScanStage": 0
    }
    ```

=== "Scan Stage 1"

    Stage 1 additionally gets you the faction this Ship belongs to.

    ``` json hl_lines="8"
    {
        "timestamp": "2026-12-12T11:42:48Z",
        "event": "ShipTargeted",
        "TargetLocked": true,
        "Ship": "diamondbackxl",
        "Ship_Localised": "Diamondback Explorer",
        "ScanStage": 1,
        "Faction": "Syndicate of Albardhas"
    }
    ```

=== "Scan Stage 2"

    Stage 2 adds the Shield percentage and Hull health, as well as any local bounties and the target's legal status

    ``` json  hl_lines="8-9 11-15" 
    {
        "timestamp": "2026-12-12T11:42:49Z",
        "event": "ShipTargeted",
        "TargetLocked": true,
        "Ship": "diamondbackxl",
        "Ship_Localised": "Diamondback Explorer",
        "ScanStage": 2,
        "ShieldHealth": 100.0,
        "HullHealth": 100.0,
        "Faction": "Syndicate of Albardhas",
        "LegalStatus": "Hunter",
        "LocalUnconfirmedFactionFine": 0,
        "LocalUnconfirmedFactionBounty": 0,
        "LocalUnconfirmedPowerFine": 0,
        "LocalUnconfirmedPowerBounty": 0
    }
    ```

=== "Scan Stage 3"

    Stage 3 is the final scan stage and includes the pilot name and any global bounties / fines

    ``` json hl_lines="8 9 15 16"
    {
        "timestamp": "2026-12-12T11:42:54Z",
        "event": "ShipTargeted",
        "TargetLocked": true,
        "Ship": "diamondbackxl",
        "Ship_Localised": "Diamondback Explorer",
        "ScanStage": 3,
        "PilotName": "$npc_name_decorate:#name=Tonie Robinson;",
        "PilotName_Localised": "Tonie Robinson",
        "PilotRank": "Elite",
        "ShieldHealth": 100.0,
        "HullHealth": 100.0,
        "Faction": "Syndicate of Albardhas",
        "LegalStatus": "Hunter",
        "GlobalFine": 0,
        "GlobalBounty": 392250,
        "LocalUnconfirmedFactionFine": 0,
        "LocalUnconfirmedFactionBounty": 0,
        "LocalUnconfirmedPowerFine": 0,
        "LocalUnconfirmedPowerBounty": 0
    }
    ```

=== "Scan Stage 3 + Subtarget"

    Once at Stage 3, it is possible to subtarget submodules. The selected module is reflected in the Journal event

    ``` json hl_lines="21-23"
    {
        "timestamp": "2026-12-12T11:43:00Z",
        "event": "ShipTargeted",
        "TargetLocked": true,
        "Ship": "diamondbackxl",
        "Ship_Localised": "Diamondback Explorer",
        "ScanStage": 3,
        "PilotName": "$npc_name_decorate:#name=Tonie Robinson;",
        "PilotName_Localised": "Tonie Robinson",
        "PilotRank": "Elite",
        "ShieldHealth": 100.0,
        "HullHealth": 100.0,
        "Faction": "Syndicate of Albardhas",
        "LegalStatus": "Hunter",
        "GlobalFine": 0,
        "GlobalBounty": 392250,
        "LocalUnconfirmedFactionFine": 0,
        "LocalUnconfirmedFactionBounty": 0,
        "LocalUnconfirmedPowerFine": 0,
        "LocalUnconfirmedPowerBounty": 0,
        "Subsystem": "$int_powerplant_size4_class3_name;",
        "Subsystem_Localised": "Power Plant",
        "SubsystemHealth": 100.0
    }
    ```

    !!! warning "Journal consistency"

        Note that the game does not write a journal entry for _every_ subtarget change. If the player scrolls through subtargets quickly, some events may be dropped.

=== "Untarget"

    The game writes an entry when the player deselects an active target

    ``` json  hl_lines="4"
    {
        "timestamp": "2026-12-12T11:43:49Z",
        "event": "ShipTargeted",
        "TargetLocked": false
    }
    ```
