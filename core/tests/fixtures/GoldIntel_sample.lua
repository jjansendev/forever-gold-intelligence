
-- SYNTHETIC test fixture in the format WoW writes SavedVariables. Item ids 9000001+ are not real.
GoldIntelDB = {
	["schema"] = 1,
	["addonVersion"] = "0.1.0",
	["clientBuild"] = "1.60.1.71037",
	["account"] = {
		["lastReplicateT"] = 1795000000,
	},
	["settings"] = {
		["keepScans"] = 10,
		["scanBatch"] = 500,
	},
	["items"] = {
		[9000001] = {
			["name"] = "Test Ore",
			["q"] = 1,
			["sell"] = 5,
			["stack"] = 20,
			["t"] = 1795000000,
		},
		[9000002] = {
			["name"] = "Test Bar \"Refined\"",
			["q"] = 1,
			["sell"] = 12,
			["stack"] = 20,
			["t"] = 1795000000,
		},
	},
	["characters"] = {
		["Player-0-0A1B2C3D"] = {
			["info"] = {
				["name"] = "Testchar",
				["class"] = "WARRIOR",
				["race"] = "Orc",
				["level"] = 32,
				["faction"] = "horde",
				["region"] = "us",
				["guid"] = "Player-0-0A1B2C3D",
				["t"] = 1795000000,
			},
			["money"] = {
				["copper"] = 1234567,
				["t"] = 1795003600,
			},
			["seq"] = 3,
			["moneyLog"] = {
				{
					["seq"] = 1,
					["t"] = 1795000100,
					["delta"] = 2500,
					["bal"] = 1232500,
					["ctx"] = "loot",
				}, -- [1]
				{
					["seq"] = 2,
					["t"] = 1795000200,
					["delta"] = -500,
					["bal"] = 1232000,
					["ctx"] = "repair",
				}, -- [2]
				{
					["seq"] = 3,
					["t"] = 1795000300,
					["delta"] = -50000,
					["bal"] = 1182000,
					["ctx"] = "mail",
				}, -- [3]
			},
			["professions"] = {
				["Mining"] = {
					["skill"] = 150,
					["max"] = 225,
					["skillLine"] = 186,
					["t"] = 1795000000,
				},
				["First Aid"] = {
					["skill"] = 80,
					["max"] = 150,
					["via"] = "GetSkillLineInfo",
					["t"] = 1795000000,
				},
			},
			["recipes"] = {
				[9100001] = {
					["name"] = "Smelt Test Bar",
					["prof"] = "Mining",
					["diff"] = 1,
					["out"] = 9000002,
					["qmin"] = 1,
					["qmax"] = 1,
					["reagents"] = {
						{
							9000001, -- [1]
							2, -- [2]
						}, -- [1]
					},
					["t"] = 1795000000,
				},
			},
			["inventory"] = {
				["bags"] = {
					["t"] = 1795003600,
					["items"] = {
						[9000001] = 40,
					},
				},
			},
		},
		["Player-0-0FFFFFFF"] = {
			["info"] = {
				["name"] = "Bankalt",
				["level"] = 1,
				["faction"] = "horde",
				["region"] = "us",
				["t"] = 1795000000,
			},
			["moneyLog"] = {
				{
					["seq"] = 1,
					["t"] = 1795000900,
					["delta"] = 50000,
					["bal"] = 50000,
					["ctx"] = "mail",
				}, -- [1]
			},
		},
	},
	["vendors"] = {
		[3333] = {
			["name"] = "Test Vendor",
			["zone"] = "Orgrimmar",
			["t"] = 1795000000,
			["items"] = {
				[9000003] = {
					20, -- [1]
					1, -- [2]
					0, -- [3]
				},
			},
		},
	},
	["scans"] = {
		{
			["id"] = "Player-0-0A1B2C3D-1795001000",
			["t"] = 1795001000,
			["mode"] = "replicate",
			["status"] = "complete",
			["complete"] = true,
			["faction"] = "horde",
			["zone"] = "Orgrimmar",
			["subzone"] = "",
			["neutral"] = false,
			["count"] = 5,
			["entries"] = {
				"9000001,20,2000,1500,1,1,", -- [1]
				"9000001,10,1100,0,1,1,", -- [2]
				"9000002,5,1500,0,1,1,", -- [3]
				"9000004,1,90000,50000,2,30,item:9000004:0:0:0:0:0:1203:0", -- [4]
				"garbage-row", -- [5]
			},
		}, -- [1]
		{
			["id"] = "Player-0-0A1B2C3D-1795002000",
			["t"] = 1795002000,
			["status"] = "failed",
			["faction"] = "horde",
			["entries"] = {
			},
		}, -- [2]
	},
	["sessions"] = {
		{
			["id"] = "Player-0-0A1B2C3D-1795000000",
			["char"] = "Player-0-0A1B2C3D",
			["startT"] = 1795000000,
			["endT"] = 1795003600,
			["startMoney"] = 1230000,
			["endMoney"] = 1234567,
			["zone"] = "Arathi Highlands",
			["lootCopper"] = 2500,
			["otherCopper"] = -500,
			["items"] = {
				[9000001] = 40,
			},
		}, -- [1]
	},
	["diagnostics"] = {
		["t"] = 1795000000,
		["clientBuild"] = "1.60.1.71037",
		["results"] = {
			["auctionScan"] = {
				["ok"] = true,
				["missing"] = "",
			},
			["skillLines"] = {
				["ok"] = false,
				["missing"] = "GetNumSkillLines,GetSkillLineInfo",
			},
		},
	},
}
GoldIntelCharDB = nil
