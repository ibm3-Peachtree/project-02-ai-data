import json
import pandas as pd
from neo4j import GraphDatabase

class GyeonggiBus:
    def __init__(self, neo4j_app):
        self.app = neo4j_app
        
        # 1. 정류소 정보 로드 시 MOBILE_NO와 STATION_ID를 문자열로 지정
        self.busstops_csv = pd.read_excel(
            '../data/GGD_StationInfo_M_경기도정류소정보.xlsx',
            dtype={'MOBILE_NO': str, 'STATION_ID': str}
        )
        
        # 결측치 제거 후 경기도 표준인 5자리 문자열로 포맷팅 (앞에 0 채우기)
        self.busstops_csv['MOBILE_NO'] = self.busstops_csv['MOBILE_NO'].fillna('').astype(str).str.strip()
        self.busstops_csv['MOBILE_NO'] = self.busstops_csv['MOBILE_NO'].apply(lambda x: x.split('.')[0].zfill(5) if (x and x != 'nan') else '미정차')
        
        # 2. 노선 정보 로드
        self.bus_route_csv = pd.read_excel(
            '../data/GGD_RouteInfo_M_경기도버스노선정보.xlsx',
            dtype={'노선ID': str}
        )
        
        self.bus_route_csv = self.bus_route_csv.drop_duplicates(subset=['노선ID'])
        self.bus_route_csv = self.bus_route_csv.fillna('제공된 정보 없음')

    def _parse_and_optimize_time(self, t_str):
        """시간 문자열 포맷팅 및 야간 심야 전철/버스 정합성을 위한 24시~26시 체계 보정"""
        if pd.isna(t_str) or not str(t_str).strip() or str(t_str) == '제공된 정보 없음':
            return None
        t_str = str(t_str).strip().replace(":", "")
        if len(t_str) >= 4:
            hh = t_str[0:2]
            mm = t_str[2:4]
            # 자정 이후 심야 시간대 래핑 보정
            if hh == "00": hh = "24"
            elif hh == "01": hh = "25"
            elif hh == "02": hh = "26"
            return f"{hh}:{mm}"
        return None

    def add_gyeonggi_busstops(self, tx, node_id, ars_id, name, x, y):
        # 마스터 정류소 노드는 서울과 통일된 속성 체계(is_master, type)를 설정합니다.
        query = """
        MERGE (s:Station {node_id: $node_id})
        ON CREATE SET s.name = $name, 
                      s.x = $x, 
                      s.y = $y, 
                      s.ars_id = $ars_id,
                      s.type = 'BUS',
                      s.is_master = true
        ON MATCH SET  s.name = $name, 
                      s.x = $x, 
                      s.y = $y, 
                      s.ars_id = $ars_id,
                      s.type = 'BUS',
                      s.is_master = true
        """
        tx.run(query, node_id=node_id, ars_id=ars_id, name=name, x=x, y=y)
    
    def generate_gyeonggi_busstops(self):
        with self.app.driver.session() as session:
            print("경기 마스터 버스 정류소(:Station) 입력 시작...")
            for _, row in self.busstops_csv.iterrows():
                session.execute_write(
                    self.add_gyeonggi_busstops, 
                    str(row['STATION_ID']),
                    str(row['MOBILE_NO']), 
                    row['STATION_NM'], 
                    float(row['X']), 
                    float(row['Y'])
                )
            print(f"총 {len(self.busstops_csv)}개의 경기 마스터 버스 정류소 완료!")
            
    def add_gyeonggi_buses(self, tx, region, route_id, num, startpoint, endpoint, starttime, endtime, weekday_term, weekend_term):
        # 노선정보 적재를 위한 메서드 구현 (기존의 유실 부분 원복 보완)
        query = """
        MERGE (r:Route {route_id: $route_id})
        ON CREATE SET r.num = $num,
                      r.startpoint = $startpoint, 
                      r.endpoint = $endpoint, 
                      r.starttime = $starttime, 
                      r.endtime = $endtime, 
                      r.term = $weekday_term,
                      r.term_weekend = $weekend_term,
                      r.type = 'BUS',
                      r.region = $region
        ON MATCH SET  r.num = $num,
                      r.startpoint = $startpoint, 
                      r.endpoint = $endpoint, 
                      r.starttime = $starttime, 
                      r.endtime = $endtime, 
                      r.term = $weekday_term,
                      r.term_weekend = $weekend_term,
                      r.type = 'BUS',
                      r.region = $region
        """
        tx.run(query, region=region, route_id=route_id, num=num, 
               startpoint=startpoint, endpoint=endpoint, 
               starttime=starttime, endtime=endtime, 
               weekday_term=weekday_term, weekend_term=weekend_term)

    def generate_gyeonggi_buses(self):
        with self.app.driver.session() as session:
            print("경기 버스 노선(:Route) 입력 시작...")

            for _, row in self.bus_route_csv.iterrows():
                r_id = str(row['노선ID']).strip()
                if not r_id or r_id in ('0', 'nan', '제공된 정보 없음'):
                    continue
                if r_id.endswith('.0'):
                    r_id = r_id[:-2]
                
                up_start = self._parse_and_optimize_time(row['상행첫차'])
                down_start = self._parse_and_optimize_time(row['하행첫차'])
                up_end = self._parse_and_optimize_time(row['상행막차'])
                down_end = self._parse_and_optimize_time(row['하행막차'])
                
                start_times = [t for t in [up_start, down_start] if t]
                end_times = [t for t in [up_end, down_end] if t]
                
                final_starttime = min(start_times) if start_times else "05:00"
                final_endtime = max(end_times) if end_times else "23:30"
                
                agency = str(row['관할관청']).strip()
                if agency and agency != '제공된 정보 없음' and len(agency) > 1:
                    clean_agency = agency[:-1]
                    final_region = f"경기/{clean_agency}"
                else:
                    final_region = "경기"
                    
                session.execute_write(
                    self.add_gyeonggi_buses, 
                    final_region,     
                    r_id,                   
                    str(row['노선번호']),     
                    str(row['기점']), 
                    str(row['종점']), 
                    final_starttime,
                    final_endtime,
                    str(row['주중배차간격']),  
                    str(row['주말배차간격'])
                )
            print(f"총 {len(self.bus_route_csv)}개의 경기 버스 노선 처리 완료!")
            
    def generate_gyeonggi_bus_rels(self):
        with self.app.driver.session() as session:
            route_station_df = pd.read_excel(
                '../data/GGD_RouteStationInfo_M_경기도버스경유정보.xlsx',
                dtype=str
            )
            print("1단계: 경기 노선별 플랫폼 정류소 노드 생성 및 마스터 노드 연결(BOARD/ALIGHT) 중...")
            route_station_df['STA_ORDER'] = pd.to_numeric(route_station_df['STA_ORDER']).astype(int)
            stop_data = route_station_df.to_dict('records')
            
            # ⭐️ [핵심 수정] 경기 버스 노선별 플랫폼 노드("410000001_G5100") 생성 및
            # 마스터 노드와의 고유 연결 통로(BOARD/ALIGHT) 생성. 서울과 동일하게 대기시간 5.7분(342초) 주입
            # 경기 버스 노선별 플랫폼 노드 생성 및 연결 쿼리 (Null Safety 보강 버전)
            platform_and_stops_query = """
            UNWIND $batch AS row
            
            // DB에 등록된 마스터 노드와 노선 노드를 찾습니다.
            MATCH (r:Route {route_id: row.ROUTE_ID})
            MATCH (m:Station {node_id: row.STATION_ID, is_master: true})
            
            // ⭐️ [교정]: m.node_id 대신 데이터프레임에서 유입된 row.STATION_ID를 직접 사용하여 null 방어
            WITH r, m, row, row.STATION_ID + "_" + row.ROUTE_NAME AS platform_id
            WHERE platform_id IS NOT NULL
            
            // 플랫폼 가상 노드 생성
            MERGE (p:Station {node_id: platform_id})
            ON CREATE SET p.name = m.name + " (" + row.ROUTE_NAME + ")",
                          p.x = m.x,
                          p.y = m.y,
                          p.ars_id = m.ars_id,
                          p.type = 'BUS',
                          p.route_id = r.route_id,
                          p.route_num = r.num,
                          p.is_master = false
                          
            // 노선 진입 매핑 관계 바인딩
            MERGE (r)-[rel:STOPS_AT]->(p)
            SET rel.sequence = toInteger(row.STA_ORDER)
            
            // 환승 통제용 엣지 및 버스 환승 대기 비용(5.7분 = 342초) 주입
            MERGE (m)-[b:BOARD]->(p)
            ON CREATE SET b.duration_normal = 342, b.duration_rush = 342, b.type = 'BUS'
            
            MERGE (p)-[a:ALIGHT]->(m)
            ON CREATE SET a.duration_normal = 0, a.duration_rush = 0, a.type = 'BUS'
            """
            session.run(platform_and_stops_query, batch=stop_data)
            
            print("2단계: 경기 가상 플랫폼 간 주행 경로(NEXT_STOP) 격리 전개 및 소요시간 반영 중...")
            # ⭐️ [핵심 수정] 경기도의 NEXT_STOP 관계선이 마스터 노드가 아닌, 
            # 고유 캡슐화된 노선별 가상 플랫폼 노드(_노선명)끼리만 개별적으로 흐르도록 공간을 완전히 격리합니다.
            next_stop_query = """
            MATCH (r:Route)-[rel1:STOPS_AT]->(p1:Station)
            MATCH (r)-[rel2:STOPS_AT]->(p2:Station)
            WHERE rel2.sequence = rel1.sequence + 1
              AND p1.is_master = false AND p2.is_master = false
            
            WITH r, p1, p2,
                 point({longitude: toFloat(p1.x), latitude: toFloat(p1.y)}) AS p1_geo,
                 point({longitude: toFloat(p2.x), latitude: toFloat(p2.y)}) AS p2_geo
            
            WITH r, p1, p2, toInteger(round(point.distance(p1_geo, p2_geo))) AS calculated_dist
            
            // 버스 주행 산출 공식 유지 (정차 페널티 20초 및 최소 60초 보장 처리)
            WITH r, p1, p2, calculated_dist,
                 CASE 
                   WHEN calculated_dist IS NOT NULL THEN
                     CASE 
                       WHEN (toInteger(calculated_dist / 5.8) + 20) < 60 THEN 60
                       ELSE (toInteger(calculated_dist / 5.8) + 20)
                     END
                   ELSE 120 
                 END AS bus_duration_base
                 
            // 이제 경기도 버스도 동일 노선의 플랫폼 노드 간에만 안전하게 순수 이동시간이 축적됩니다.
            MERGE (p1)-[n:NEXT_STOP {route_id: r.route_id}]->(p2)
            ON CREATE SET n.route_num = r.num,
                          n.distance = calculated_dist,
                          n.duration_normal = bus_duration_base,
                          n.duration_rush = bus_duration_base + 50,
                          n.type = 'BUS'
            ON MATCH SET  n.route_num = r.num,
                          n.distance = calculated_dist,
                          n.duration_normal = bus_duration_base,
                          n.duration_rush = bus_duration_base + 50,
                          n.type = 'BUS'
            """
            session.run(next_stop_query)
            print("경기도 버스 모든 플랫폼 전용 순수 이동시간(NEXT_STOP) 자립 구축 완료!")