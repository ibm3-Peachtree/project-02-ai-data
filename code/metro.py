import json
import math
import pandas as pd
from neo4j import GraphDatabase

class Metro:
    def __init__(self, app):
        """
        :param app: main.py에 정의된 BusGraphApp 인스턴스 (driver 포함)
        """
        self.driver = app.driver

    def calculate_distance(self, lat1, lng1, lat2, lng2):
        """하버사인 공식을 이용해 두 좌표 사이의 거리(m)를 계산합니다."""
        R = 6371000.0  # 지구 반지름 (미터)
        
        phi1 = math.radians(lat1)
        phi2 = math.radians(lat2)
        delta_phi = math.radians(lat2 - lat1)
        delta_lambda = math.radians(lng2 - lng1)
        
        a = math.sin(delta_phi / 2.0) ** 2 + \
            math.cos(phi1) * math.cos(phi2) * \
            math.sin(delta_lambda / 2.0) ** 2
        c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
        
        return round(R * c, 2)

    def _parse_time_string(self, time_str):
        """'054530' 또는 54530 형태의 입력값을 '05:45' 형태로 변환합니다."""
        if pd.isna(time_str) or not str(time_str).strip():
            return None
        
        # 문자열화 및 공백 제거 후 6자리 포맷팅
        s = str(int(float(time_str))).zfill(6)
        return f"{s[0:2]}:{s[2:4]}"

    def preprocess_schedule_csv(self, csv_file_path):
        print(f"📊 [시간표 데이터 가공] CSV 파일 분석 중: {csv_file_path}")
        df = pd.read_csv(csv_file_path, encoding="cp949")
        df['parsed_line'] = df['호선'].astype(str).str.lstrip('0').str.strip()
        
        schedule_map = {}
        grouped = df.groupby('parsed_line')
        for line_name, group in grouped:
            min_first = group['첫차시간'].dropna().min()
            max_last = group['막차시간'].dropna().max()
            
            start_time_formatted = self._parse_time_string(min_first)
            end_time_formatted = self._parse_time_string(max_last)
            
            # [핵심 보정] 24시, 25시, 26시 체계로 야간 막차 시간 연장
            if end_time_formatted:
                if end_time_formatted.startswith("00:"):
                    end_time_formatted = end_time_formatted.replace("00:", "24:", 1)
                elif end_time_formatted.startswith("01:"):
                    end_time_formatted = end_time_formatted.replace("01:", "25:", 1)
                elif end_time_formatted.startswith("02:"):
                    end_time_formatted = end_time_formatted.replace("02:", "26:", 1)
                
            schedule_map[line_name] = {
                "starttime": start_time_formatted if start_time_formatted else "05:00",
                "endtime": end_time_formatted if end_time_formatted else "23:59"
            }
            
        return schedule_map

    def load_metro_data(self, json_file_path="data-metro-line-1.0.0.json", csv_file_path=None):
        """JSON 데이터를 읽어 지하철 노선 정보를 적재하며, 플랫폼 노드 ID 포맷을 정제합니다."""
        
        schedule_map = {}
        if csv_file_path:
            try:
                schedule_map = self.preprocess_schedule_csv(csv_file_path)
                print(f"✅ [시간표 매칭 성공] 노선별 가공 완료: {list(schedule_map.keys())}")
            except Exception as e:
                print(f"❌ [시간표 매칭 실패] CSV 로드 중 오류 발생 (기본값 대체): {e}")

        print(f"\n[지하철 데이터 적재 시작] 파일 경로: {json_file_path}")
        
        with open(json_file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            
        with self.driver.session() as session:
            for line_info in data.get("DATA", []):
                line_id = line_info.get("line")          # 예: "1호선"
                line_name = line_info.get("line_name")    # 예: "수도권 전철 1호선"
                line_color = line_info.get("color")       # 예: "#0052A4"
                
                line_schedule = schedule_map.get(line_id, {"starttime": "05:00", "endtime": "23:59"})
                subway_start = line_schedule["starttime"]
                subway_end = line_schedule["endtime"]
                
                print(f"-> {line_name} 적재 중... (운행시간: {subway_start} ~ {subway_end})")
                
                # Route(노선) 생성 또는 업데이트
                route_query = """
                MERGE (r:Route {route_id: $route_id})
                ON CREATE SET r.name = $name, r.type = 'SUBWAY', r.color = $color,
                              r.starttime = $starttime, r.endtime = $endtime,
                              r.region = '수도권'
                ON MATCH SET r.name = $name, r.type = 'SUBWAY', r.color = $color,
                             r.starttime = $starttime, r.endtime = $endtime,
                             r.region = '수도권'
                """
                session.run(
                    route_query, 
                    route_id=line_id, 
                    name=line_name, 
                    color=line_color,
                    starttime=subway_start,
                    endtime=subway_end
                )
                
                # 역(Station) 정보 및 간선(NEXT_STOP) 생성
                for edge in line_info.get("node", []):
                    stations = edge.get("station", [])
                    if len(stations) < 2:
                        continue
                        
                    st1 = stations[0]
                    st2 = stations[1]
                    
                    distance = self.calculate_distance(st1['lat'], st1['lng'], st2['lat'], st2['lng'])
                    duration_normal = max(int(distance / 11), 60)
                    duration_rush = duration_normal + 30 
                    
                    # 1. 물리 마스터 역 ID 규격 유지
                    master_id1 = f"SUBWAY_{st1['station_cd']}"
                    master_id2 = f"SUBWAY_{st2['station_cd']}"
                    
                    # ⭐️ 2. [요청 반영] 가상 플랫폼 역 ID에서 SUBWAY 제거 후 정제 (예: "0150_1호선")
                    platform_id1 = f"{st1['station_cd']}_{line_id}"  
                    platform_id2 = f"{st2['station_cd']}_{line_id}"  
                    
                    # 3. 마스터 노드 및 플랫폼 노드 분리 생성 및 연결
                    station_query = """
                    // --- 역 1 영역 ---
                    MERGE (m1:Station {node_id: $mid1})
                    ON CREATE SET m1.name = $name1, m1.x = $lng1, m1.y = $lat1, m1.type = 'SUBWAY', m1.station_cd = $cd1, m1.fr_code = $fr1, m1.is_master = true
                    ON MATCH SET m1.name = $name1, m1.x = $lng1, m1.y = $lat1, m1.type = 'SUBWAY', m1.station_cd = $cd1, m1.fr_code = $fr1, m1.is_master = true

                    MERGE (p1:Station {node_id: $pid1})
                    ON CREATE SET p1.name = $name1 + " (" + $line_id + ")", p1.x = $lng1, p1.y = $lat1, p1.type = 'SUBWAY', p1.is_master = false, p1.route_id = $route_id
                    ON MATCH SET p1.name = $name1 + " (" + $line_id + ")", p1.x = $lng1, p1.y = $lat1, p1.type = 'SUBWAY', p1.is_master = false, p1.route_id = $route_id

                    // 지하철 탑승 대기 시간 통계치 5.93분 = 356초 주입
                    MERGE (m1)-[b1:BOARD]->(p1) ON CREATE SET b1.duration_normal = 356, b1.duration_rush = 356, b1.type = 'SUBWAY'
                    MERGE (p1)-[a1:ALIGHT]->(m1) ON CREATE SET a1.duration_normal = 0, a1.duration_rush = 0, a1.type = 'SUBWAY'


                    // --- 역 2 영역 ---
                    MERGE (m2:Station {node_id: $mid2})
                    ON CREATE SET m2.name = $name2, m2.x = $lng2, m2.y = $lat2, m2.type = 'SUBWAY', m2.station_cd = $cd2, m2.fr_code = $fr2, m2.is_master = true
                    ON MATCH SET m2.name = $name2, m2.x = $lng2, m2.y = $lat2, m2.type = 'SUBWAY', m2.station_cd = $cd2, m2.fr_code = $fr2, m2.is_master = true

                    MERGE (p2:Station {node_id: $pid2})
                    ON CREATE SET p2.name = $name2 + " (" + $line_id + ")", p2.x = $lng2, p2.y = $lat2, p2.type = 'SUBWAY', p2.is_master = false, p2.route_id = $route_id
                    ON MATCH SET p2.name = $name2 + " (" + $line_id + ")", p2.x = $lng2, p2.y = $lat2, p2.type = 'SUBWAY', p2.is_master = false, p2.route_id = $route_id

                    MERGE (m2)-[b2:BOARD]->(p2) ON CREATE SET b2.duration_normal = 356, b2.duration_rush = 356, b2.type = 'SUBWAY'
                    MERGE (p2)-[a2:ALIGHT]->(m2) ON CREATE SET a2.duration_normal = 0, a2.duration_rush = 0, a2.type = 'SUBWAY'


                    // --- 노선 소속 관계 매핑 ---
                    WITH p1, p2
                    MATCH (r:Route {route_id: $route_id})
                    MERGE (r)-[:STOPS_AT]->(p1)
                    MERGE (r)-[:STOPS_AT]->(p2)
                    """
                    session.run(
                        station_query,
                        mid1=master_id1, pid1=platform_id1, name1=st1['name'], lat1=st1['lat'], lng1=st1['lng'], cd1=st1['station_cd'], fr1=st1['fr_code'],
                        mid2=master_id2, pid2=platform_id2, name2=st2['name'], lat2=st2['lat'], lng2=st2['lng'], cd2=st2['station_cd'], fr2=st2['fr_code'],
                        line_id=line_id, route_id=line_id
                    )
                    
                    # 4. 주행 관계선(NEXT_STOP) 밀폐 연결
                    rel_query = """
                    MATCH (p1:Station {node_id: $pid1})
                    MATCH (p2:Station {node_id: $pid2})
                    
                    MERGE (p1)-[r1:NEXT_STOP {route_id: $route_id}]->(p2)  
                    ON CREATE SET r1.distance = $distance, r1.route_name = $route_name,
                                  r1.duration_normal = $duration_normal, r1.duration_rush = $duration_rush,
                                  r1.type = 'SUBWAY'
                    ON MATCH SET r1.distance = $distance, r1.route_name = $route_name,
                                 r1.duration_normal = $duration_normal, r1.duration_rush = $duration_rush,
                                 r1.type = 'SUBWAY'
                    
                    MERGE (p2)-[r2:NEXT_STOP {route_id: $route_id}]->(p1)  
                    ON CREATE SET r2.distance = $distance, r2.route_name = $route_name,
                                  r2.duration_normal = $duration_normal, r2.duration_rush = $duration_rush,
                                  r2.type = 'SUBWAY'
                    ON MATCH SET r2.distance = $distance, r2.route_name = $route_name,
                                 r2.duration_normal = $duration_normal, r2.duration_rush = $duration_rush,
                                 r2.type = 'SUBWAY'
                    """
                    
                    session.run(
                        rel_query,
                        pid1=platform_id1, 
                        pid2=platform_id2,
                        route_id=line_id, 
                        route_name=line_name,
                        distance=distance, 
                        duration_normal=duration_normal,  
                        duration_rush=duration_rush
                    )
                    
        print("[완료] 접두사를 제거한 '코드_호선명' 규격 기반 지하철 플랫폼 적재 완료!")